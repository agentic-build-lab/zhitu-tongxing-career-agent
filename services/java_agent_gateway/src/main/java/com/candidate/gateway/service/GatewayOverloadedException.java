package com.candidate.gateway.service;

public class GatewayOverloadedException extends RuntimeException {
    public GatewayOverloadedException() {
        super("Java gateway upstream concurrency limit reached");
    }
}
