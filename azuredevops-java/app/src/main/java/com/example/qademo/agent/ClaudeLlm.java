package com.example.qademo.agent;

import com.anthropic.client.AnthropicClient;
import com.anthropic.core.JsonValue;
import com.anthropic.core.http.HttpResponseFor;
import com.anthropic.core.http.StreamResponse;
import com.anthropic.errors.AnthropicIoException;
import com.anthropic.errors.AnthropicServiceException;
import com.anthropic.errors.RateLimitException;
import com.anthropic.helpers.BetaMessageAccumulator;
import com.anthropic.models.beta.messages.BetaCacheControlEphemeral;
import com.anthropic.models.beta.messages.BetaJsonOutputFormat;
import com.anthropic.models.beta.messages.BetaMessage;
import com.anthropic.models.beta.messages.BetaOutputConfig;
import com.anthropic.models.beta.messages.BetaRawMessageStreamEvent;
import com.anthropic.models.beta.messages.BetaTextBlockParam;
import com.anthropic.models.beta.messages.BetaThinkingConfigAdaptive;
import com.anthropic.models.beta.messages.MessageCreateParams;
import com.coolhandlabs.coolhand.integrations.anthropic.CoolhandAnthropic;
import com.example.qademo.Json;
import com.example.qademo.Log;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** The real model: the Claude API, through the official Anthropic Java SDK. */
public class ClaudeLlm implements Llm {
    private static final Log log = Log.get("agent.llm");

    private final AnthropicClient client;
    private final String model;
    private final String effort;

    public ClaudeLlm(String model, String effort) {
        // coolhand-java's Anthropic integration captures every call at the SDK's
        // HTTP layer, with no changes here (the Python runtime gets the same from
        // `import coolhand`). Without a COOLHAND_API_KEY it is a plain client.
        this.client = CoolhandAnthropic.client(options -> options.maxRetries(3));
        this.model = model;
        this.effort = effort;
    }

    /** The parsed answer and the Anthropic request ID, which links the call to its Coolhand trace. */
    @Override
    public Answer complete(Request request) {
        MessageCreateParams params = MessageCreateParams.builder()
                .model(model)
                .maxTokens(64000)
                // On a safety decline, the API re-runs the request on Anthropic's
                // recommended fallback model instead of failing the run.
                .addBeta("server-side-fallback-2026-07-01")
                .fallbacksDefault()
                .thinking(BetaThinkingConfigAdaptive.builder().build())
                .outputConfig(BetaOutputConfig.builder()
                        .effort(BetaOutputConfig.Effort.of(effort))
                        .format(BetaJsonOutputFormat.builder().schema(schema(Llm.withMetadata(request.schema()))).build())
                        .build())
                .systemOfBetaTextBlockParams(List.of(
                        BetaTextBlockParam.builder().text(METADATA_BLOCK).build(),
                        // The generator material is identical for every call until a PR
                        // changes it, so it comes next and is cached. The output schema is
                        // part of the cached prefix, so each call type (generate and fix,
                        // revise, critic) keeps its own cache entry, reused for 5 minutes.
                        BetaTextBlockParam.builder().text(request.reference())
                                .cacheControl(BetaCacheControlEphemeral.builder().build()).build(),
                        BetaTextBlockParam.builder().text(request.system()).build()))
                .addUserMessage(request.task())
                .build();

        Reply reply;
        try {
            reply = Improvement.callContext(request.purpose(), () -> {
                try (HttpResponseFor<StreamResponse<BetaRawMessageStreamEvent>> response =
                             client.beta().messages().withRawResponse().createStreaming(params);
                     StreamResponse<BetaRawMessageStreamEvent> stream = response.parse()) {
                    BetaMessageAccumulator accumulator = BetaMessageAccumulator.create();
                    stream.stream().forEach(accumulator::accumulate);
                    return new Reply(accumulator.message(), response.requestId().orElse(null));
                }
            });
        } catch (RateLimitException err) {
            throw new LlmError("rate limited: " + err.getMessage(), err);
        } catch (AnthropicServiceException err) {
            throw new LlmError("Claude API error " + err.statusCode() + ": " + err.getMessage(), err);
        } catch (AnthropicIoException err) {
            throw new LlmError("can't reach the Claude API: " + err.getMessage(), err);
        }
        BetaMessage message = reply.message();
        String requestId = reply.requestId();

        var usage = message.usage();
        String stopReason = message.stopReason().map(Object::toString).orElse(null);
        Map<String, Object> fields = new LinkedHashMap<>();
        fields.put("purpose", request.purpose());
        fields.put("model", message.model().toString());
        fields.put("stop_reason", stopReason);
        fields.put("input_tokens", usage.inputTokens());
        fields.put("output_tokens", usage.outputTokens());
        fields.put("cache_read_tokens", usage.cacheReadInputTokens().orElse(null));
        fields.put("cache_write_tokens", usage.cacheCreationInputTokens().orElse(null));
        fields.put("request_id", requestId);
        log.info("llm call", fields);
        if ("refusal".equals(stopReason)) throw new LlmError("the model declined this request, including on the fallback model");
        if ("max_tokens".equals(stopReason)) throw new LlmError("the answer was cut off at max_tokens");
        String text = message.content().stream().flatMap(block -> block.text().stream()).map(t -> t.text()).findFirst().orElse(null);
        if (text == null) throw new LlmError("no text in the answer (stop_reason " + stopReason + ")");
        ObjectNode answer = (ObjectNode) Json.parse(text);
        // The label is for Coolhand, which sees the raw answer; the agent never uses it.
        answer.remove("request_metadata");
        return new Answer(answer, requestId);
    }

    private record Reply(BetaMessage message, String requestId) {}

    private static BetaJsonOutputFormat.Schema schema(ObjectNode schema) {
        BetaJsonOutputFormat.Schema.Builder out = BetaJsonOutputFormat.Schema.builder();
        schema.fields().forEachRemaining(e -> out.putAdditionalProperty(
                e.getKey(), JsonValue.from(Json.MAPPER.convertValue(e.getValue(), Object.class))));
        return out.build();
    }
}
