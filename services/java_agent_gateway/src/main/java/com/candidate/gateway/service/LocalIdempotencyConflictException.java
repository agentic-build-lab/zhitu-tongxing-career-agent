package com.candidate.gateway.service;

public class LocalIdempotencyConflictException extends RuntimeException {
    public LocalIdempotencyConflictException() {
        super("idempotency key is already in flight with a different payload");
    }
}
