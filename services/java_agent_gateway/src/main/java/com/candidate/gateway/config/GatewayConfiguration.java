package com.candidate.gateway.config;

import java.net.http.HttpClient;
import java.util.concurrent.Semaphore;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class GatewayConfiguration {
    @Bean
    HttpClient runtimeHttpClient(AgentGatewayProperties properties) {
        return HttpClient.newBuilder()
                .connectTimeout(properties.connectTimeout())
                .version(HttpClient.Version.HTTP_1_1)
                .followRedirects(HttpClient.Redirect.NEVER)
                .build();
    }

    @Bean
    Semaphore upstreamAdmission(AgentGatewayProperties properties) {
        return new Semaphore(properties.maxConcurrentUpstream(), true);
    }
}
