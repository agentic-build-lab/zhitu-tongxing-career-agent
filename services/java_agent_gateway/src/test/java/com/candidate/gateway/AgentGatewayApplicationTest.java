package com.candidate.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import com.candidate.gateway.config.AgentGatewayProperties;
import com.candidate.gateway.service.RuntimeGatewayService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;

@SpringBootTest(
        webEnvironment = SpringBootTest.WebEnvironment.NONE,
        properties = {
            "agent-gateway.inbound-api-key=inbound_context_key_1234567890",
            "agent-gateway.upstream-api-key=upstream_context_key_123456789",
            "agent-gateway.runtime-base-url=http://127.0.0.1:65534",
            "agent-gateway.max-concurrent-upstream=3"
        })
class AgentGatewayApplicationTest {
    @Autowired AgentGatewayProperties properties;
    @Autowired RuntimeGatewayService gatewayService;

    @Test
    void contextLoadsWithExplicitSecretsAndBounds() {
        assertThat(properties.maxConcurrentUpstream()).isEqualTo(3);
        assertThat(gatewayService).isNotNull();
    }
}
