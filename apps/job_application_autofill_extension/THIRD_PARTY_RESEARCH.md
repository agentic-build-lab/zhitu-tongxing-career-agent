# 开源网申助手调研记录

核对日期：2026-08-19。

- OpenJobAutofill：<https://github.com/Br1an67/OpenJobAutofill>，MIT；核对时最近提交为 2026-05-13。可复用思想：AI 只看字段目录、本地规则优先、低置信度待处理、永不自动提交。
- JobApplyAutofill：<https://github.com/aaa-wxl/JobApplyAutofill>。同类本地优先实现，可复用思想：简历实际值不发送给 AI、人工确认后提交。
- Resume Bridge：<https://github.com/cloud-oc/resume-bridge>；README 标注 MIT，但核对时仓库根目录未见许可证文件，因此不复制源码。可借鉴交互：结构化资料库、简历导入、开放题草稿、人工复核和北森/Moka/牛客/前程无忧等适配分层。
- JobAutoFillAI：<https://github.com/robindev2026-a11y/JobAutoFillAI>。可借鉴交互：保存默认 PDF/DOCX 简历、规则与模型并行匹配，以及 Workday、Greenhouse、Lever、Ashby、SmartRecruiters 的独立适配器。当前项目只吸收附件和适配器分层思路。
- resume_fill：<https://github.com/daiweixiao/resume_fill>。可借鉴交互：不依赖固定 CSS 类的通用扫描、动态页面重新扫描、自定义下拉/单选/日期处理，以及对 Shadow DOM、同源内嵌页的兼容思路。
- HelpResume：<https://github.com/funnyjacy/HelpResume>。可借鉴点是对 React 受控输入框补发原生事件、北森/Moka 定向兼容和简历解析；项目较新，不作为稳定底座。
- JobFill：<https://github.com/Thesirloc/job-autofill>。多简历标签和站点适配接口值得参考，但核对时未见许可证文件，不复制源码。
- JobMatchAI：<https://github.com/wadekarg/JobMatchAI>。可复用思想：填入前显示可勾选的审阅面板，而不是直接把全部匹配项写进网页。
- Skyvern：<https://github.com/Skyvern-AI/skyvern>。可复用思想：表单字段提取、显式映射、映射验证、多页表单和文件上传；体量及运行依赖不适合直接嵌入当前桌面系统。
- OpenResume：<https://github.com/xitanggg/open-resume>，AGPL-3.0。适合作为 PDF 简历解析和 ATS 可读性参考，不直接复制到当前主体。
- AIHawk：<https://github.com/feder-cr/Jobs_Applier_AI_Agent_AIHawk>，AGPL-3.0，已于 2026-05-17 归档，且第三方平台插件已移除；不作为底座。

本项目最终采用“自有产品壳 + 固定 MIT 兼容内核 + 本项目安全补丁”的方式：保留已审计的字段扫描核心，重做品牌、界面、导入流程和默认简历附件；其他项目仅用于比较交互和兼容策略。现有系统已有候选人事实库、审批门、平台隔离和投递审计，直接引入完整自动投递机器人会造成重复存储、权限扩大和最终提交边界冲突。
