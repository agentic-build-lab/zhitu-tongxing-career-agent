package com.candidate.gateway.service;

import com.candidate.gateway.runtime.GatewayResponse;
import com.candidate.gateway.runtime.RuntimeClient;
import com.fasterxml.jackson.databind.JsonNode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;
import org.springframework.stereotype.Service;

@Service
public class RuntimeGatewayService {
    private final RuntimeClient runtimeClient;
    private final Semaphore admission;
    private final ConcurrentHashMap<String, InFlightSubmission> inFlight =
            new ConcurrentHashMap<>();

    public RuntimeGatewayService(RuntimeClient runtimeClient, Semaphore admission) {
        this.runtimeClient = runtimeClient;
        this.admission = admission;
    }

    public GatewayResponse submit(
            JsonNode body, String idempotencyKey, String requestId) {
        String fingerprint = fingerprint(body);
        InFlightSubmission candidate = new InFlightSubmission(fingerprint);
        InFlightSubmission existing = inFlight.putIfAbsent(idempotencyKey, candidate);
        if (existing != null) {
            if (!MessageDigest.isEqual(
                    existing.fingerprint().getBytes(StandardCharsets.UTF_8),
                    fingerprint.getBytes(StandardCharsets.UTF_8))) {
                throw new LocalIdempotencyConflictException();
            }
            return join(existing.result());
        }

        if (!admission.tryAcquire()) {
            inFlight.remove(idempotencyKey, candidate);
            throw new GatewayOverloadedException();
        }
        try {
            GatewayResponse result = runtimeClient.submit(
                    body, idempotencyKey, requestId);
            candidate.result().complete(result);
            return result;
        } catch (RuntimeException exception) {
            candidate.result().completeExceptionally(exception);
            throw exception;
        } finally {
            admission.release();
            inFlight.remove(idempotencyKey, candidate);
        }
    }

    public GatewayResponse getJob(String jobId, String requestId) {
        return admitted(() -> runtimeClient.getJob(jobId, requestId));
    }

    public GatewayResponse cancelJob(String jobId, String requestId) {
        return admitted(() -> runtimeClient.cancelJob(jobId, requestId));
    }

    int availablePermits() {
        return admission.availablePermits();
    }

    private GatewayResponse admitted(java.util.function.Supplier<GatewayResponse> call) {
        if (!admission.tryAcquire()) {
            throw new GatewayOverloadedException();
        }
        try {
            return call.get();
        } finally {
            admission.release();
        }
    }

    private static GatewayResponse join(CompletableFuture<GatewayResponse> future) {
        try {
            return future.join();
        } catch (CompletionException exception) {
            if (exception.getCause() instanceof RuntimeException runtimeException) {
                throw runtimeException;
            }
            throw exception;
        }
    }

    private static String fingerprint(JsonNode body) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(
                    digest.digest(body.toString().getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256 unavailable", exception);
        }
    }

    private record InFlightSubmission(
            String fingerprint, CompletableFuture<GatewayResponse> result) {
        private InFlightSubmission(String fingerprint) {
            this(fingerprint, new CompletableFuture<>());
        }
    }
}
