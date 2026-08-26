# Local observability and deployment evidence

状态：`implemented_by_codex_assistance_pending_candidate_review`

## 已运行验证

- `MetricRegistry`：线程安全 counter/gauge/histogram 与 Prometheus text exposition；
- `JsonlTraceSink`：保存 `correlation_id/task_id/run_id`，对 token、secret、password、cookie、authorization、API key 类字段递归脱敏；
- `ReadinessProbe`：显式关闭 SQLite 只读连接，组件检查异常按未就绪处理；
- `/healthz`、`/readyz`、`/metrics`：本地 HTTP 测试和真实容器覆盖 200、503、JSON 与 Prometheus text；
- 10 个线程共 10,000 次 counter 更新保持一致；
- Windows/Python 3.12 全套 41 项测试以 warning-as-error 通过；运行中取消的持久化发布竞态修复后，定向用例连续 10 次通过；
- 既有 WSL2 Linux/Python 3.14 主机进程验证保持有效；新增 HTTP metrics 路径又随最终 Linux 容器和 kind Pod 完成真实运行验证。

## 部署工件

- `deployment/Dockerfile`：Python 3.12 slim、固定数值 UID/GID 10001、健康检查、显式数据卷，安装 `api` 可选依赖并启动鉴权异步 REST 工厂；
- `deployment/compose.yaml`：仅绑定本机端口、read-only root、`/tmp` tmpfs、no-new-privileges、持久卷；缺少 `RELIABLE_RUNTIME_API_KEY` 时失败关闭；
- `deployment/kubernetes.yaml`：PVC、单副本 Deployment、Service、liveness/readiness、数值非 root、只读 root、drop ALL capabilities、资源 requests/limits；API key 只引用运行时创建的 `reliable-runtime-secrets` Secret，不提交取值；
- `deployment/observability.compose.yaml`：固定 Prometheus 3.13.0、Grafana 13.1.0 和 OpenTelemetry Collector contrib 0.153.0；
- `scripts/verify_deployment_assets.py`：检查静态约束与常见硬编码秘密标记；
- `scripts/run_container_smoke.py`、`run_observability_smoke.py`、`run_kind_kubernetes_smoke.py`：运行、断言、生成机器可读证据并清理临时资源。

容器当前启动真实 FastAPI/Uvicorn 边界，而不是仅启动健康检查 CLI。运行时事件库和
API job 库使用 `/data` 上两个独立 SQLite 路径；Python 运行时仍是持久化事实源。
最终本地运行结果：

- Docker build：PASS；镜像 ID `sha256:3bcf6b47fcd30f91cd1e87a171a0cef1ca04375854ad09ad672526006ce4e80e`；
- 强化容器 smoke：PASS；UID 10001、只读 root、drop ALL、no-new-privileges、鉴权、metrics、幂等和跨容器重建持久化均通过；
- 可观测性 Compose smoke：PASS；Prometheus target 为 `up`，Grafana 数据源已配置，OTel Collector 已抓取并导出运行时 metrics；
- 临时 kind smoke：PASS；PVC Bound、Pod Ready、Secret 引用、API/metrics、任务持久化、worker 2→1 滚动变更和回滚到 2 全部通过；
- 三份证据分别位于 `work/container_smoke_20260803.json`、`work/observability_smoke_20260803.json`、`work/kubernetes_smoke_20260803.json`；验证后临时容器、卷、Compose 栈和 kind 集群均已删除。

## 明确边界

这是单台 Windows 主机上的 Docker Desktop 与临时单节点 kind 验证。OTel 当前以 Prometheus receiver + debug exporter 验证采集链，不等于应用内完整分布式 tracing；也没有生产告警、长期留存、TLS、生产 IAM、Ingress、NetworkPolicy、Autoscaling、HA、托管 Kubernetes、事故响应或客户流量。候选人尚未独立复现和确认，简历仍未授权；只能写成“本地工程工件待本人复核”，不能写成生产部署或运维经历。
