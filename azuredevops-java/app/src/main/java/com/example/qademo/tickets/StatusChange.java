package com.example.qademo.tickets;

import java.time.Instant;

/** One status change. The first entry is the ticket's creation, in its first status (fromStatus null). */
public record StatusChange(Instant at, String fromStatus, String toStatus) {}
