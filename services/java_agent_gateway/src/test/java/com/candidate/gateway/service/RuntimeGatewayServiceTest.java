package com.candidate.gateway.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.candidate.gateway.runtime.GatewayResponse;
import com.candidate.gateway.runtime.RuntimeClient;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class RuntimeGatewayServiceTest {
    private final ObjectMapper objectMapper = new ObjectMapper();

    @Test
    void coalescesConcurrentIdenticalSubmissions() throws Exception {
        BlockingClient client = new BlockingClient();
        RuntimeGatewayService service = new RuntimeGatewayService(client, new Semaphore(1, true));
        JsonNode body = objectMapper.readTree("{\"task_id\":\"task_1\"}");
        try (ExecutorService executor = Executors.newFixedThreadPool(2)) {
            Future<GatewayResponse> first = executor.submit(
                    () -> service.submit(body, "same_key_001", "request_1"));
            assertThat(client.started.await(1, TimeUnit.SECONDS)).isTrue();
            CountDownLatch secondStarted = new CountDownLatch(1);
            Future<GatewayResponse> second = executor.submit(() -> {
                secondStarted.countDown();
                return service.submit(body, "same_key_001", "request_2");
            });
            assertThat(secondStarted.await(1, TimeUnit.SECONDS)).isTrue();
            assertThatThrownBy(() -> second.get(250, TimeUnit.MILLISECONDS))
                    .isInstanceOf(TimeoutException.class);
            client.release.countDown();

            assertThat(first.get(1, TimeUnit.SECONDS).body().get("job_id").asText())
                    .isEqualTo("job_1");
            assertThat(second.get(1, TimeUnit.SECONDS).body().get("job_id").asText())
                    .isEqualTo("job_1");
            assertThat(client.calls).hasValue(1);
            assertThat(service.availablePermits()).isEqualTo(1);
        }
    }

    @Test
    void rejectsDifferentPayloadForAnInFlightKey() throws Exception {
        BlockingClient client = new BlockingClient();
        RuntimeGatewayService service = new RuntimeGatewayService(client, new Semaphore(1));
        try (ExecutorService executor = Executors.newSingleThreadExecutor()) {
            Future<GatewayResponse> first = executor.submit(() -> service.submit(
                    objectMapper.readTree("{\"task_id\":\"task_1\"}"),
                    "conflict_key_001",
                    "request_1"));
            assertThat(client.started.await(1, TimeUnit.SECONDS)).isTrue();

            assertThatThrownBy(() -> service.submit(
                    objectMapper.readTree("{\"task_id\":\"task_2\"}"),
                    "conflict_key_001",
                    "request_2"))
                    .isInstanceOf(LocalIdempotencyConflictException.class);
            client.release.countDown();
            first.get(1, TimeUnit.SECONDS);
        }
    }

    @Test
    void failsFastWhenTheUpstreamConcurrencyBoundIsFull() throws Exception {
        BlockingClient client = new BlockingClient();
        RuntimeGatewayService service = new RuntimeGatewayService(client, new Semaphore(1));
        try (ExecutorService executor = Executors.newSingleThreadExecutor()) {
            Future<GatewayResponse> first = executor.submit(() -> service.submit(
                    objectMapper.readTree("{\"task_id\":\"task_1\"}"),
                    "first_key_001",
                    "request_1"));
            assertThat(client.started.await(1, TimeUnit.SECONDS)).isTrue();

            assertThatThrownBy(() -> service.submit(
                    objectMapper.readTree("{\"task_id\":\"task_2\"}"),
                    "second_key_001",
                    "request_2"))
                    .isInstanceOf(GatewayOverloadedException.class);
            client.release.countDown();
            first.get(1, TimeUnit.SECONDS);
            assertThat(service.availablePermits()).isEqualTo(1);
        }
    }

    private static final class BlockingClient implements RuntimeClient {
        private final CountDownLatch started = new CountDownLatch(1);
        private final CountDownLatch release = new CountDownLatch(1);
        private final AtomicInteger calls = new AtomicInteger();

        @Override
        public GatewayResponse submit(JsonNode body, String key, String requestId) {
            calls.incrementAndGet();
            started.countDown();
            try {
                if (!release.await(1, TimeUnit.SECONDS)) {
                    throw new IllegalStateException("test release timed out");
                }
            } catch (InterruptedException exception) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(exception);
            }
            return new GatewayResponse(
                    202,
                    new ObjectMapper().createObjectNode().put("job_id", "job_1"),
                    Map.of());
        }

        @Override
        public GatewayResponse getJob(String jobId, String requestId) {
            throw new UnsupportedOperationException();
        }

        @Override
        public GatewayResponse cancelJob(String jobId, String requestId) {
            throw new UnsupportedOperationException();
        }
    }
}
