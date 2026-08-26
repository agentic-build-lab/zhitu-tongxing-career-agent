package com.candidate.gateway.web;

import com.candidate.gateway.config.AgentGatewayProperties;
import com.candidate.gateway.runtime.GatewayResponse;
import com.candidate.gateway.service.RuntimeGatewayService;
import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.util.UriComponentsBuilder;

@Validated
@RestController
@RequestMapping("/v1")
public class GatewayController {
    private final RuntimeGatewayService gatewayService;
    private final AgentGatewayProperties properties;

    public GatewayController(
            RuntimeGatewayService gatewayService,
            AgentGatewayProperties properties) {
        this.gatewayService = gatewayService;
        this.properties = properties;
    }

    @PostMapping("/agent-jobs")
    ResponseEntity<JsonNode> submit(
            @RequestHeader("X-API-Key") String apiKey,
            @RequestHeader("Idempotency-Key")
                    @Size(min = 8, max = 128)
                    @Pattern(regexp = "[A-Za-z0-9._:-]+")
                    String idempotencyKey,
            @RequestHeader(value = "X-Request-ID", required = false)
                    @Size(max = 128)
                    String requestId,
            @RequestBody JsonNode body) {
        authenticate(apiKey);
        return response(gatewayService.submit(
                body, idempotencyKey, requestId(requestId)));
    }

    @GetMapping("/agent-jobs/{jobId}")
    ResponseEntity<JsonNode> getJob(
            @RequestHeader("X-API-Key") String apiKey,
            @RequestHeader(value = "X-Request-ID", required = false) String requestId,
            @PathVariable @NotBlank String jobId) {
        authenticate(apiKey);
        return response(gatewayService.getJob(jobId, requestId(requestId)));
    }

    @PostMapping("/agent-jobs/{jobId}/cancel")
    ResponseEntity<JsonNode> cancelJob(
            @RequestHeader("X-API-Key") String apiKey,
            @RequestHeader(value = "X-Request-ID", required = false) String requestId,
            @PathVariable @NotBlank String jobId) {
        authenticate(apiKey);
        return response(gatewayService.cancelJob(jobId, requestId(requestId)));
    }

    private void authenticate(String supplied) {
        if (!MessageDigest.isEqual(
                supplied.getBytes(StandardCharsets.UTF_8),
                properties.inboundApiKey().getBytes(StandardCharsets.UTF_8))) {
            throw new UnauthorizedGatewayException();
        }
    }

    private static String requestId(String supplied) {
        return supplied == null || supplied.isBlank()
                ? "java_req_" + UUID.randomUUID().toString().replace("-", "")
                : supplied;
    }

    private static ResponseEntity<JsonNode> response(GatewayResponse upstream) {
        HttpHeaders headers = new HttpHeaders();
        upstream.headers().forEach((name, value) -> {
            if (!name.equalsIgnoreCase(HttpHeaders.LOCATION)) {
                headers.set(name, value);
            }
        });
        JsonNode jobId = upstream.body().get("job_id");
        if (upstream.status() == 202 && jobId != null && jobId.isTextual()) {
            headers.setLocation(UriComponentsBuilder
                    .fromPath("/v1/agent-jobs/{jobId}")
                    .buildAndExpand(jobId.asText())
                    .encode()
                    .toUri());
        }
        return ResponseEntity.status(upstream.status()).headers(headers).body(upstream.body());
    }
}
