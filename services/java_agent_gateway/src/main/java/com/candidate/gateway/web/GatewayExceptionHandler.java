package com.candidate.gateway.web;

import com.candidate.gateway.runtime.UpstreamUnavailableException;
import com.candidate.gateway.service.GatewayOverloadedException;
import com.candidate.gateway.service.LocalIdempotencyConflictException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.ConstraintViolationException;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingRequestHeaderException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice
public class GatewayExceptionHandler {
    private final ObjectMapper objectMapper;

    public GatewayExceptionHandler(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
    }

    @ExceptionHandler(UnauthorizedGatewayException.class)
    ResponseEntity<JsonNode> unauthorized(Exception exception, HttpServletRequest request) {
        return problem(HttpStatus.UNAUTHORIZED, "authentication_required", exception.getMessage(), request, false);
    }

    @ExceptionHandler(MissingRequestHeaderException.class)
    ResponseEntity<JsonNode> missingHeader(
            MissingRequestHeaderException exception, HttpServletRequest request) {
        if ("X-API-Key".equalsIgnoreCase(exception.getHeaderName())) {
            return unauthorized(exception, request);
        }
        return problem(HttpStatus.BAD_REQUEST, "missing_required_header", exception.getMessage(), request, false);
    }

    @ExceptionHandler(LocalIdempotencyConflictException.class)
    ResponseEntity<JsonNode> conflict(Exception exception, HttpServletRequest request) {
        return problem(HttpStatus.CONFLICT, "idempotency_conflict", exception.getMessage(), request, false);
    }

    @ExceptionHandler(GatewayOverloadedException.class)
    ResponseEntity<JsonNode> overloaded(Exception exception, HttpServletRequest request) {
        return problem(HttpStatus.TOO_MANY_REQUESTS, "gateway_overloaded", exception.getMessage(), request, true);
    }

    @ExceptionHandler(UpstreamUnavailableException.class)
    ResponseEntity<JsonNode> unavailable(Exception exception, HttpServletRequest request) {
        return problem(HttpStatus.BAD_GATEWAY, "upstream_unavailable", exception.getMessage(), request, true);
    }

    @ExceptionHandler({MethodArgumentNotValidException.class, ConstraintViolationException.class})
    ResponseEntity<JsonNode> invalid(Exception exception, HttpServletRequest request) {
        return problem(HttpStatus.UNPROCESSABLE_ENTITY, "request_validation_failed", exception.getMessage(), request, false);
    }

    private ResponseEntity<JsonNode> problem(
            HttpStatus status,
            String code,
            String detail,
            HttpServletRequest request,
            boolean retryable) {
        String requestId = request.getHeader("X-Request-ID");
        if (requestId == null || requestId.isBlank()) {
            requestId = "java_req_" + UUID.randomUUID().toString().replace("-", "");
        }
        ObjectNode body = objectMapper.createObjectNode();
        body.put("type", "https://local.invalid/problems/" + code);
        body.put("title", status.getReasonPhrase());
        body.put("status", status.value());
        body.put("detail", detail);
        body.put("instance", request.getRequestURI());
        body.put("code", code);
        body.put("request_id", requestId);
        body.put("retryable", retryable);
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_PROBLEM_JSON);
        headers.set("X-Request-ID", requestId);
        if (status == HttpStatus.TOO_MANY_REQUESTS) {
            headers.set("Retry-After", "1");
        }
        return ResponseEntity.status(status).headers(headers).body(body);
    }
}
