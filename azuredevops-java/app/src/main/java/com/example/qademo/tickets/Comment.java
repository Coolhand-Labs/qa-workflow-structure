package com.example.qademo.tickets;

import java.time.Instant;

/** author is the commenter, or TicketSystem.AGENT for the agent's own comments. */
public record Comment(String author, Instant created, String body) {}
