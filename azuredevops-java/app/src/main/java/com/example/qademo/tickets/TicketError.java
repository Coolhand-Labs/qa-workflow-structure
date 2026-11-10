package com.example.qademo.tickets;

/** A ticketing-system call failed: unreachable, refused, or the ticket isn't in a state that allows the move. */
public class TicketError extends RuntimeException {
    public TicketError(String message) {
        super(message);
    }

    public TicketError(String message, Throwable cause) {
        super(message, cause);
    }
}
