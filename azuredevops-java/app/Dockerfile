# syntax=docker/dockerfile:1
# The Azure DevOps demo's listener, poller and agent (Java 25 on Amazon Corretto, the current long-term
# support Java, free to use in production). Coolhand's Java SDK comes straight from its GitHub repository
# at the commit pinned in ../docker-compose.yml (COOLHAND_JAVA_REF); nothing of it is vendored here.
FROM maven:3.9-amazoncorretto-25 AS build
ARG COOLHAND_JAVA_REF
ADD https://github.com/Coolhand-Labs/coolhand-java.git#${COOLHAND_JAVA_REF} /build/coolhand-java
RUN mvn -B -q -f /build/coolhand-java/pom.xml install -DskipTests
WORKDIR /build/app
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src src
RUN mvn -B -q package -DskipTests

FROM amazoncorretto:25
WORKDIR /srv
COPY --from=build /build/app/target/lib /srv/app/lib
COPY --from=build /build/app/target/qa-demo-ado-app.jar /srv/app/qa-demo-ado-app.jar
# shared/ and generator/ are mounted from the repository root at /srv (see docker-compose.yml).
ENV QADEMO_ROOT=/srv
EXPOSE 8000
HEALTHCHECK --interval=5s --retries=20 CMD ["curl", "-fsS", "-o", "/dev/null", "http://localhost:8000/health"]
CMD ["java", "-jar", "/srv/app/qa-demo-ado-app.jar"]
