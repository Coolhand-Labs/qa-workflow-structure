package com.example.qademo.jira;

import java.time.Instant;

/** author is the Jira username. */
public record Comment(String author, Instant created, String body) {}
