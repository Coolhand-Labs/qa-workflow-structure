package com.example.qademo.agent;

import com.coolhandlabs.coolhand.Coolhand;
import com.coolhandlabs.coolhand.CreatorType;
import com.coolhandlabs.coolhand.DeclaredContext;
import com.coolhandlabs.coolhand.FeedbackResponse;
import com.coolhandlabs.coolhand.LlmRequestLogFeedback;
import com.coolhandlabs.coolhand.Sentiment;
import com.example.qademo.Log;
import com.example.qademo.Py;
import com.example.qademo.Shared;
import com.example.qademo.tickets.Comment;
import com.fasterxml.jackson.databind.JsonNode;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Supplier;
import java.util.stream.Collectors;

/**
 * The improvement layer: what the agent tells Coolhand Labs. See "Improvement layer" in the plan.
 *
 * <p>Coolhand records every Claude API call by itself: {@link ClaudeLlm} builds its
 * Anthropic client through coolhand-java's Anthropic integration, which captures
 * each call at the SDK's HTTP layer.
 * This class adds what it can't see on its own:
 * <ul>
 *   <li>which part of the agent made each call (a workload for the agent and a
 *       template per call type: generate, revise, fix, critic), and
 *   <li>how the human review of each plan version went: Pass Review is a
 *       "like", Fail Review a "dislike" with the review comments as the
 *       explanation. The feedback is matched to the Claude call that produced
 *       the plan through its Anthropic request ID, stored in plan_versions.
 * </ul>
 *
 * <p>From traces, feedback and outcomes Coolhand finds recurring problems and
 * proposes changes to generator/ as pull requests. Without a
 * COOLHAND_API_KEY everything here does nothing.
 */
public final class Improvement {
    private static final Log log = Log.get("agent.improvement");

    public static final String REPORTER = Shared.AGENT.get("coolhand").get("reporter").asText();
    public static final JsonNode WORKLOAD = Shared.AGENT.get("coolhand").get("workload");

    private Improvement() {}

    /** Run one Claude call labelled with the agent's workload and the call type. */
    public static <T> T callContext(String purpose, Supplier<T> call) {
        if (!Coolhand.isConfigured()) return call.get();
        String key = WORKLOAD.get("key").asText();
        DeclaredContext context = DeclaredContext.builder().reporter(REPORTER)
                .workload(key, WORKLOAD.get("name").asText(), WORKLOAD.get("description").asText())
                .template(key + "/" + purpose, purpose).build();
        return Coolhand.withContext(context, call::get);
    }

    /** What reportReview sends (as the Python runtime builds it): the like or dislike, matched on the Anthropic request ID. */
    public static Map<String, Object> reviewFeedback(String requestId, String outcome, String ticketKey, int version,
                                                     List<Comment> comments) {
        String explanation;
        if (outcome.equals("pass")) {
            explanation = "Passed human review in Azure DevOps (" + ticketKey + ", plan version " + version + ").";
        } else if (!comments.isEmpty()) {
            explanation = "Failed human review in Azure DevOps (" + ticketKey + ", plan version " + version + "). Review comments:\n"
                          + comments.stream().map(c -> "- " + c.author() + ": " + Py.collapse(c.body())).collect(Collectors.joining("\n"));
        } else {
            explanation = "Failed human review in Azure DevOps (" + ticketKey + ", plan version " + version + ") with no comments.";
        }
        Map<String, Object> feedback = new LinkedHashMap<>();
        feedback.put("llm_provider_unique_id", requestId);
        feedback.put("sentiment", outcome.equals("pass") ? "like" : "dislike");
        feedback.put("explanation", explanation);
        feedback.put("creator_type", "human");
        return feedback;
    }

    /** Send a review outcome to Coolhand as feedback on the call that wrote the plan. Never throws. */
    public static boolean reportReview(String requestId, String outcome, String ticketKey, int version, List<Comment> comments) {
        Optional<Coolhand> coolhand = Coolhand.global();
        if (coolhand.isEmpty()) return false;
        if (requestId == null || requestId.isEmpty()) {
            log.warning("no Claude request ID for this plan version; review not reported",
                        Log.fields("ticket", ticketKey, "version", version));
            return false;
        }
        Map<String, Object> feedback = reviewFeedback(requestId, outcome, ticketKey, version, comments);
        Optional<FeedbackResponse> response;
        try {
            response = coolhand.get().createFeedback(LlmRequestLogFeedback.builder()
                    .llmProviderUniqueId(requestId)
                    .sentiment(outcome.equals("pass") ? Sentiment.LIKE : Sentiment.DISLIKE)
                    .explanation((String) feedback.get("explanation"))
                    .creatorType(CreatorType.HUMAN).build());
        } catch (RuntimeException err) {   // the improvement layer must never break the review flow
            log.warning("couldn't send review feedback to Coolhand", Log.fields(
                    "ticket", ticketKey, "version", version, "error", err.getClass().getSimpleName() + ": " + err.getMessage()));
            return false;
        }
        // Coolhand fills llm_request_log_id when it matched the feedback to the traced call.
        log.info("review reported to Coolhand", Log.fields(
                "ticket", ticketKey, "version", version, "outcome", outcome, "comments", comments.size(),
                "sent", response.isPresent(), "matched_log", response.map(FeedbackResponse::llmRequestLogId).orElse(null)));
        return response.isPresent();
    }
}
