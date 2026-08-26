package com.candidate.gateway.web;

public class UnauthorizedGatewayException extends RuntimeException {
    public UnauthorizedGatewayException() {
        super("a valid gateway X-API-Key is required");
    }
}
