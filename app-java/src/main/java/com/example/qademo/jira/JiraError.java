package com.example.qademo.jira;

public class JiraError extends RuntimeException {
    public JiraError(String message) {
        super(message);
    }

    public JiraError(String message, Throwable cause) {
        super(message, cause);
    }
}
