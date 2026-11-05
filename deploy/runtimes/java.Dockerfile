# The Java runtime of the listener, poller and agent (app-java/, with the
# Coolhand SDK from coolhand-java/). Chosen with APP_RUNTIME=java in .env; see
# "Runtimes" in qa_workflow_plan.md. Amazon Corretto 25, the current long-term
# support Java, free to use in production (GPLv2 with the Classpath Exception).
FROM maven:3.9-amazoncorretto-25 AS build
WORKDIR /build
COPY coolhand-java /build/coolhand-java
COPY app-java /build/app-java
RUN --mount=type=cache,target=/root/.m2 \
    mvn -B -q -f coolhand-java/pom.xml install -DskipTests \
 && mvn -B -q -f app-java/pom.xml package -DskipTests

FROM amazoncorretto:25
WORKDIR /srv
COPY --from=build /build/app-java/target/lib /srv/app-java/lib
COPY --from=build /build/app-java/target/qa-demo-app.jar /srv/app-java/qa-demo-app.jar
COPY shared /srv/shared
ENV QADEMO_ROOT=/srv
EXPOSE 8000
HEALTHCHECK --interval=5s --retries=20 CMD ["curl", "-fsS", "-o", "/dev/null", "http://localhost:8000/health"]
CMD ["java", "-jar", "/srv/app-java/qa-demo-app.jar"]
