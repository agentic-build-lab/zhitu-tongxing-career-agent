param(
    [string]$MasterCatalog = "outputs/job_intelligence_master_catalog_round15_2026_08_04.json",
    [string]$OutputJson = "outputs/job_requirement_cross_market_analysis_v10_2026_08_04.json",
    [string]$OutputMarkdown = "outputs/job_requirement_cross_market_analysis_v10_2026_08_04.md"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Resolve-ProjectPath([string]$path) {
    if ([System.IO.Path]::IsPathRooted($path)) { return $path }
    return Join-Path $projectRoot $path
}

function To-SearchText([object]$value) {
    if ($null -eq $value) { return "" }
    return ($value | ConvertTo-Json -Depth 20 -Compress)
}

function Escape-Markdown([object]$value) {
    return ([string]$value).Replace('|', '\|').Replace("`r", ' ').Replace("`n", ' ')
}

$themeDefinitions = @(
    [pscustomobject]@{ id='requirements_to_production_delivery'; label='需求到上线/交付/运维'; regex='部署|上线|交付|实施|落地|运维|集成|试点|全生命周期|闭环' },
    [pscustomobject]@{ id='communication_and_cross_functional_drive'; label='沟通与跨团队推动'; regex='沟通|协作|协同|跨部门|对接|协调|汇报|培训|推动' },
    [pscustomobject]@{ id='rag_agent_workflow'; label='RAG / Agent / 工作流'; regex='RAG|Agent|AGENT|智能体|工作流|Workflow|workflow|知识库|向量数据库|向量库' },
    [pscustomobject]@{ id='business_problem_discovery'; label='发现或拆解业务问题'; regex='需求|痛点|场景|流程|调研|业务问题|用户研究|客户' },
    [pscustomobject]@{ id='evaluation_testing_safety'; label='评测/测试/安全/权限'; regex='评测|评估|测试|安全|权限|审计|验收|合规|指标|监控|回放|容灾' },
    [pscustomobject]@{ id='documentation_training_adoption'; label='文档、培训与采用'; regex='文档|培训|手册|SOP|知识沉淀|采用|推广|操作指南|实践指南' },
    [pscustomobject]@{ id='python_application_development'; label='Python应用开发'; regex='Python|python' },
    [pscustomobject]@{ id='roi_cost_business_outcome'; label='ROI、成本或业务结果'; regex='ROI|成本|收益|效率|降本|提效|业务价值|转化率|采用率|准确率' },
    [pscustomobject]@{ id='data_modeling_database_bi'; label='数据/数据库/向量库/BI'; regex='数据库|数据处理|数据分析|数据治理|SQL|MySQL|PostgreSQL|NoSQL|BI|向量库|向量数据库|数据仓库' },
    [pscustomobject]@{ id='open_source_demo_portfolio'; label='开源、Demo或作品案例'; regex='开源|Demo|demo|作品|案例|项目经验|技术文章|论文|GitHub|github' },
    [pscustomobject]@{ id='concurrency_ha_performance_observability'; label='并发、高可用、性能、可观测'; regex='并发|高可用|性能|可观测|追踪|Trace|trace|重试|降级|限流|幂等|恢复|容错|稳定性' },
    [pscustomobject]@{ id='fine_tuning_inference_optimization'; label='微调/训练/推理优化'; regex='微调|LoRA|QLoRA|训练|推理优化|模型量化|蒸馏' },
    [pscustomobject]@{ id='linux_docker_kubernetes_model_serving'; label='Linux/Docker/K8s/模型服务'; regex='Linux|linux|Docker|docker|Kubernetes|kubernetes|K8s|k8s|vLLM|Ollama|Xinference|模型部署|模型服务' }
)

$masterPath = Resolve-ProjectPath $MasterCatalog
$master = Get-Content -Raw -Encoding UTF8 $masterPath | ConvertFrom-Json
$records = New-Object System.Collections.Generic.List[object]

foreach ($dataset in @($master.datasets)) {
    $datasetPath = Resolve-ProjectPath ([string]$dataset.path)
    $document = Get-Content -Raw -Encoding UTF8 $datasetPath | ConvertFrom-Json
    foreach ($record in @($document.records)) { $records.Add($record) }
}

$uniqueIds = @($records.canonicalId | Sort-Object -Unique)
if ($records.Count -ne $uniqueIds.Count) {
    throw "Duplicate canonicalId detected: records=$($records.Count), unique=$($uniqueIds.Count)"
}

$detailed = @($records | Where-Object { $_.completeness.level -in @('complete','substantive') })
$coded = foreach ($record in $detailed) {
    $workAndRequirements = (To-SearchText $record.workContent) + ' ' + (To-SearchText $record.candidateRequirements)
    $requirementsOnly = To-SearchText $record.candidateRequirements
    $themeFlags = [ordered]@{}
    foreach ($theme in $themeDefinitions) {
        $haystack = if ($theme.id -eq 'open_source_demo_portfolio') { $requirementsOnly } else { $workAndRequirements }
        $themeFlags[$theme.id] = [bool]($haystack -match $theme.regex)
    }
    [pscustomobject][ordered]@{
        canonicalId = $record.canonicalId
        employerClass = $record.taxonomy.employerClass
        matches = [pscustomobject]$themeFlags
    }
}

$themeCounts = foreach ($theme in $themeDefinitions) {
    $count = @($coded | Where-Object { $_.matches.($theme.id) -eq $true }).Count
    [pscustomobject][ordered]@{
        id = $theme.id
        label = $theme.label
        observedStructuredMatch = $count
        denominator = $detailed.Count
        percentage = [math]::Round(($count * 100.0 / $detailed.Count), 1)
        method = 'regex_on_workContent_and_candidateRequirements'
    }
}

$employerClassCounts = foreach ($group in @($records | Group-Object { $_.taxonomy.employerClass } | Sort-Object Name)) {
    [pscustomobject][ordered]@{ id=$group.Name; count=$group.Count; percentage=[math]::Round(($group.Count * 100.0 / $records.Count),1) }
}

$roleFamilies = foreach ($record in $records) {
    foreach ($family in @($record.taxonomy.roleFamilies)) { if ($family) { [string]$family } }
}
$roleFamilyCounts = foreach ($group in @($roleFamilies | Group-Object | Sort-Object @{Expression='Count';Descending=$true}, @{Expression='Name';Ascending=$true})) {
    [pscustomobject][ordered]@{ id=$group.Name; count=$group.Count }
}

$bachelorMentioned = @($records | Where-Object { (To-SearchText $_.jobBasics.education) -match '本科|学士|硕士|博士' }).Count
$automationAccepted = @($records | Where-Object { ((To-SearchText $_.candidateRequirements) + ' ' + (To-SearchText $_.jobBasics.education)) -match '自动化' }).Count
$experienceGapHeuristic = @($records | Where-Object {
    $experience = [string]$_.jobBasics.experience
    $assessment = To-SearchText $_.candidateAssessment.hardGaps
    (($experience -match '1-3年|3-5年|5-10年|2年|3年|工作经验|实习') -or ($assessment -match '经验|年限|实习')) -and
    ($experience -notmatch '^经验不限$|^无经验$')
}).Count
$firstChoiceCount = @($records | Where-Object { $_.taxonomy.employerClass -in @('A1_non_internet_internal','A2_industry_ai_bridge') }).Count
$highTechCount = @($records | Where-Object { $_.taxonomy.employerClass -eq 'B1_high_tech_industry' }).Count
$secondChoiceCount = @($records | Where-Object { $_.taxonomy.employerClass -in @('C1_internet_platform','C2_ai_native') }).Count

$result = [pscustomobject][ordered]@{
    schemaVersion = 10
    generatedAt = '2026-08-04T00:00:00+08:00'
    dataset = [pscustomobject][ordered]@{
        canonicalRecords = $records.Count
        completeOrSubstantiveJd = $detailed.Count
        summaryLeadConflictOrStale = $records.Count - $detailed.Count
        frequencyDenominator = $detailed.Count
        masterCatalog = $MasterCatalog
        method = '全部详细记录重新编码；主题只扫描workContent和candidateRequirements结构化字段，作品主题只扫描candidateRequirements；结果是可复现的结构化匹配下限。'
        comparabilityCaveat = 'v7改为全量可复现编码，不能把与v6的数字差直接解释为市场趋势。'
    }
    employerClasses = @($employerClassCounts)
    roleFamilies = @($roleFamilyCounts)
    requirementThemes = @($themeCounts | Sort-Object observedStructuredMatch -Descending)
    hardConstraintSignals = [pscustomobject][ordered]@{
        bachelorOrHigherMentioned = $bachelorMentioned
        recordsWithExperienceOrInternshipGapHeuristic = $experienceGapHeuristic
        recordsExplicitlyMentioningAutomationAsAcceptedOrRelated = $automationAccepted
        caveat = '经验缺口为启发式计数；页面标签与正文冲突、优秀应届放宽等仍需逐条看candidateAssessment。'
    }
    laneConclusions = @(
        [pscustomobject]@{ lane='A1_A2_first_choice'; records=$firstChoiceCount; conclusion='继续作为主搜索轴；传统企业内部AI与行业数字化交付合计占主库约三分之二。' },
        [pscustomobject]@{ lane='B1_high_tech'; records=$highTechCount; conclusion='继续单列挑战组，不与普通传统行业成功率混算。' },
        [pscustomobject]@{ lane='C1_C2_second_choice'; records=$secondChoiceCount; conclusion='保持第二志愿；互联网平台和AI原生岗位只作精选投递与能力标杆。' }
    )
    currentHighestPriorityGaps = @(
        [pscustomobject]@{ rank=1; gap='verified_business_to_agent_delivery_case'; evidence='需求发现、Agent/RAG、上线交付和跨团队推动是最密集的共同主题。' },
        [pscustomobject]@{ rank=2; gap='formal_experience_or_real_user_pilot'; evidence='候选人目前无实习/工作，需用真实用户试点、开源协作或短期实习补足可信度，不能虚构生产经历。' },
        [pscustomobject]@{ rank=3; gap='evaluation_reliability_security'; evidence='评测、测试、安全、权限、性能和故障恢复已成为企业落地与API调用之间的主要分水岭。' },
        [pscustomobject]@{ rank=4; gap='roi_training_and_adoption'; evidence='主攻岗位持续要求培训、手册、采用率、效率和成本收益，而不只要求代码。' },
        [pscustomobject]@{ rank=5; gap='industry_scenario_packages'; evidence='咨询、物流、能源运管、旅游、出版和环境行业需要不同流程对象、指标和人工复核边界。' }
    )
    learningAndEvidenceOrder = @(
        '企业流程诊断：访谈、流程图、问题优先级、可行性与ROI',
        'Agent工程：工具调用、状态、记忆、RAG、权限和人工接管',
        '可靠性：并发、限流、重试、幂等、超时、降级、回放和可观测',
        '交付：FastAPI、数据库、异步队列、Docker、部署与故障演练',
        '产品化：PRD、原型、UAT、验收、SOP、培训和采用效果',
        '平台迁移：至少两种智能体平台完成同一流程并比较成本、质量和锁定风险',
        '行业包：咨询/办公、物流、能源运管优先，出版和环境作为扩展'
    )
    recordLevelCoding = @($coded)
}

$jsonPath = Resolve-ProjectPath $OutputJson
$markdownPath = Resolve-ProjectPath $OutputMarkdown
[System.IO.File]::WriteAllText($jsonPath, ($result | ConvertTo-Json -Depth 30), $utf8NoBom)

$lines = New-Object System.Collections.Generic.List[string]
$lines.Add('# AI Agent岗位跨企业需求分析 v10')
$lines.Add('')
$lines.Add("> $($records.Count)条跨平台去重岗位；$($detailed.Count)条完整/实质JD进入统一编码。v7使用全量可复现规则重新统计，不把与旧版数字差直接解释为趋势。")
$lines.Add('')
$lines.Add('## 企业结构')
$lines.Add('')
$lines.Add('| 企业类型 | 数量 | 占比 |')
$lines.Add('|---|---:|---:|')
foreach ($item in $employerClassCounts) { $lines.Add("| $(Escape-Markdown $item.id) | $($item.count) | $($item.percentage)% |") }
$lines.Add('')
$lines.Add("A1+A2第一志愿轴合计$firstChoiceCount条（$([math]::Round($firstChoiceCount*100.0/$records.Count,1))%）；互联网平台与AI原生合计$secondChoiceCount条（$([math]::Round($secondChoiceCount*100.0/$records.Count,1))%）；高技术挑战组$highTechCount条（$([math]::Round($highTechCount*100.0/$records.Count,1))%）。")
$lines.Add('')
$lines.Add("## $($detailed.Count)条详细JD的结构化匹配下限")
$lines.Add('')
$lines.Add('| 主题 | 匹配岗位 | 占比 |')
$lines.Add('|---|---:|---:|')
foreach ($theme in @($themeCounts | Sort-Object observedStructuredMatch -Descending)) {
    $lines.Add("| $(Escape-Markdown $theme.label) | $($theme.observedStructuredMatch) | $($theme.percentage)% |")
}
$lines.Add('')
$lines.Add('这些数字只表示结构化职责和要求字段中能明确匹配到的岗位，不是整个北京市场总体占比。')
$lines.Add('')
$lines.Add('## 下一阶段学习与证据顺序')
$lines.Add('')
$rank = 1
foreach ($item in $result.learningAndEvidenceOrder) { $lines.Add("$rank. $item"); $rank++ }
$lines.Add('')
$lines.Add('## 对当前项目的直接结论')
$lines.Add('')
$lines.Add('- “会用Codex/会调API”不构成独立能力证据；真正的区分项是如何定义问题、设计边界、验证效果、处理失败并推动用户采用。')
$lines.Add('- 可靠多智能体运行时应保留为技术底座，但必须增加面向真实业务用户的前台流程、指标、权限、UAT和复盘。')
$lines.Add('- 第一批行业包优先做咨询/办公、物流和能源运管，因为正略、博华、中电云的当前JD已给出清楚的验收方向。')
$lines.Add('- 实习不是唯一道路，但真实用户试点或开源协作必须尽快出现；否则工作年限缺口只能靠表述，不能靠事实弥补。')
$lines.Add('')
$lines.Add('机器可读文件保留每条详细JD的主题匹配布尔值，后续新增岗位可直接重跑脚本，而不再手工累加。')

[System.IO.File]::WriteAllLines($markdownPath, $lines, $utf8NoBom)

[pscustomobject]@{
    jsonPath = $jsonPath
    markdownPath = $markdownPath
    canonicalRecords = $records.Count
    detailedRecords = $detailed.Count
    uniqueCanonicalIds = $uniqueIds.Count
}
