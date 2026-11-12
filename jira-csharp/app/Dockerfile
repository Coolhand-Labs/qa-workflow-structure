# syntax=docker/dockerfile:1
# The C# Jira demo's listener, poller and agent (.NET 10, the current long-term support release).
#
# Coolhand's C# SDK comes in as the `coolhand-csharp` build context: by default
# github.com/Coolhand-Labs/coolhand-csharp at the commit pinned in ../docker-compose.yml
# (COOLHAND_CSHARP_SOURCE). It is packed into a local NuGet feed here, and the app depends on its
# packages by version. Nothing of it is vendored in this repository.
FROM mcr.microsoft.com/dotnet/sdk:10.0 AS sdk
COPY --from=coolhand-csharp . /build/coolhand-csharp
# A local checkout may carry build output from elsewhere; pack from the sources alone.
RUN find /build/coolhand-csharp -type d \( -name bin -o -name obj \) -prune -exec rm -rf {} + \
 && dotnet pack /build/coolhand-csharp/src/CoolhandLabs.Coolhand -c Release -o /build/feed -v quiet -nologo \
 && dotnet pack /build/coolhand-csharp/src/CoolhandLabs.Coolhand.Anthropic -c Release -o /build/feed -v quiet -nologo
WORKDIR /build/app
COPY nuget.config global.json ./
COPY QaDemo/QaDemo.csproj QaDemo/
COPY QaDemo.Tests/QaDemo.Tests.csproj QaDemo.Tests/
RUN dotnet restore QaDemo.Tests/QaDemo.Tests.csproj -v quiet
COPY QaDemo QaDemo
COPY QaDemo.Tests QaDemo.Tests

FROM sdk AS build
RUN dotnet publish QaDemo/QaDemo.csproj -c Release -o /build/out --no-restore -nologo -v quiet

FROM mcr.microsoft.com/dotnet/aspnet:10.0
WORKDIR /srv
COPY --from=build /build/out /srv/app
# shared/ and generator/ are mounted from the repository root at /srv (see docker-compose.yml).
ENV QADEMO_ROOT=/srv
EXPOSE 8000
HEALTHCHECK --interval=5s --retries=20 CMD ["/srv/app/QaDemo", "healthcheck"]
ENTRYPOINT ["/srv/app/QaDemo"]
