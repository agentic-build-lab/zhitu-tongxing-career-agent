param(
    [string]$MasterCatalog = "outputs/job_intelligence_master_catalog_round16_2026_08_05.json",
    [string]$OutputJson = "outputs/job_platform_segment_catalog_v7_2026_08_05.json",
    [string]$OutputMarkdown = "outputs/job_platform_segment_catalog_v7_2026_08_05.md"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Resolve-ProjectPath([string]$path) {
    if ([System.IO.Path]::IsPathRooted($path)) { return $path }
    return Join-Path $projectRoot $path
}

function Get-PrimaryPlatform([string]$rawPlatform) {
    if ($rawPlatform -match '^BOSS') { return [pscustomobject]@{ id = 'boss'; label = 'BOSS直聘' } }
    if ($rawPlatform -match '^智联') { return [pscustomobject]@{ id = 'zhaopin'; label = '智联招聘' } }
    if ($rawPlatform -match '前程无忧|51job') { return [pscustomobject]@{ id = '51job'; label = '前程无忧/51job' } }
    if ($rawPlatform -match '24365') { return [pscustomobject]@{ id = 'ncss_24365'; label = '国家大学生就业服务平台（24365）' } }
    if ($rawPlatform -match '牛客') { return [pscustomobject]@{ id = 'nowcoder'; label = '牛客' } }
    if ($rawPlatform -match '南开大学就业网') { return [pscustomobject]@{ id = 'university_job_board'; label = '高校就业网' } }
    return [pscustomobject]@{ id = 'other_public_source'; label = '其他公开来源' }
}

function Get-RecognizedSourcePlatforms([object]$record) {
    $tags = New-Object System.Collections.Generic.List[string]
    $raw = [string]$record.jobBasics.platform
    if ($raw -match 'BOSS') { $tags.Add('BOSS直聘') }
    if ($raw -match '智联') { $tags.Add('智联招聘') }
    if ($raw -match '前程无忧|51job') { $tags.Add('前程无忧/51job') }
    if ($raw -match '24365') { $tags.Add('国家大学生就业服务平台（24365）') }
    if ($raw -match '牛客') { $tags.Add('牛客') }
    if ($raw -match '南开大学就业网') { $tags.Add('高校就业网') }

    foreach ($source in @($record.evidence)) {
        $url = [string]$source.url
        if ($url -match 'zhipin\.com') { $tags.Add('BOSS直聘') }
        if ($url -match 'zhaopin\.com') { $tags.Add('智联招聘') }
        if ($url -match '51job\.com') { $tags.Add('前程无忧/51job') }
        if ($url -match 'ncss\.cn') { $tags.Add('国家大学生就业服务平台（24365）') }
        if ($url -match 'nowcoder\.com') { $tags.Add('牛客') }
    }

    return @($tags | Sort-Object -Unique)
}

function Get-MarketSegment([string]$employerClass) {
    switch ($employerClass) {
        'A1_non_internet_internal' {
            return [pscustomobject]@{
                id = 'T1_business_led_non_internet'
                label = '业务主导型非互联网企业'
                description = '企业主业不是互联网或AI产品，招聘目标主要是把AI落到内部流程、专业服务或既有业务。'
            }
        }
        'A2_industry_ai_bridge' {
            return [pscustomobject]@{
                id = 'T2_digital_and_industry_software'
                label = '数字化/行业软件/互联网，非Agent原生'
                description = '提供软件、数字化、系统集成或行业AI交付，但公司的核心业务不完全等同于Agent产品。'
            }
        }
        'C1_internet_platform' {
            return [pscustomobject]@{
                id = 'T2_digital_and_industry_software'
                label = '数字化/行业软件/互联网，非Agent原生'
                description = '提供软件、数字化、系统集成或行业AI交付，但公司的核心业务不完全等同于Agent产品。'
            }
        }
        'C2_ai_native' {
            return [pscustomobject]@{
                id = 'T3_ai_agent_native'
                label = 'AI/Agent原生企业'
                description = '公司或目标团队的核心产品直接围绕AI应用、智能体平台、Agent开发工具或相关基础设施。'
            }
        }
        'B1_high_tech_industry' {
            return [pscustomobject]@{
                id = 'H1_high_tech_challenge'
                label = '高技术行业挑战组'
                description = '机器人、智能汽车、精密自动化、AI Infra等技术密集型行业；不与普通非互联网企业混算。'
            }
        }
        default { throw "Unknown employer class: $employerClass" }
    }
}

function Escape-Markdown([object]$value) {
    if ($null -eq $value) { return 'unknown' }
    return ([string]$value).Replace('|', '\|').Replace("`r", ' ').Replace("`n", ' ')
}

$masterPath = Resolve-ProjectPath $MasterCatalog
$master = Get-Content -Raw -Encoding UTF8 $masterPath | ConvertFrom-Json
$records = New-Object System.Collections.Generic.List[object]

foreach ($dataset in @($master.datasets)) {
    $datasetPath = Resolve-ProjectPath ([string]$dataset.path)
    $document = Get-Content -Raw -Encoding UTF8 $datasetPath | ConvertFrom-Json
    foreach ($record in @($document.records)) {
        $platform = Get-PrimaryPlatform ([string]$record.jobBasics.platform)
        $segment = Get-MarketSegment ([string]$record.taxonomy.employerClass)
        $sourceUrls = @($record.evidence | ForEach-Object { $_.url } | Where-Object { $_ } | Sort-Object -Unique)
        $records.Add([pscustomobject][ordered]@{
            canonicalId = $record.canonicalId
            company = $record.companyProfile.displayName
            title = $record.jobBasics.title
            industry = $record.companyProfile.industry
            salary = $record.jobBasics.salary
            experience = $record.jobBasics.experience
            education = $record.jobBasics.education
            district = $record.jobBasics.district
            subarea = $record.jobBasics.subarea
            primaryPlatformId = $platform.id
            primaryPlatform = $platform.label
            rawPlatform = $record.jobBasics.platform
            sourcePlatforms = @(Get-RecognizedSourcePlatforms $record)
            marketSegmentId = $segment.id
            marketSegment = $segment.label
            originalEmployerClass = $record.taxonomy.employerClass
            listingStatus = $record.jobBasics.listingStatus
            actionEligible = ([string]$record.jobBasics.listingStatus -eq 'active_public')
            completeness = $record.completeness.level
            sourceUrls = $sourceUrls
        })
    }
}

$records = @($records | Sort-Object marketSegmentId, primaryPlatformId, district, company, title)
$uniqueIds = @($records.canonicalId | Sort-Object -Unique)
if ($records.Count -ne $uniqueIds.Count) {
    throw "Duplicate canonicalId detected: records=$($records.Count), unique=$($uniqueIds.Count)"
}

$segmentOrder = @(
    'T1_business_led_non_internet',
    'T2_digital_and_industry_software',
    'T3_ai_agent_native',
    'H1_high_tech_challenge'
)
$platformOrder = @('boss', 'zhaopin', '51job', 'ncss_24365', 'nowcoder', 'university_job_board', 'other_public_source')

$segmentDefinitions = @(
    Get-MarketSegment 'A1_non_internet_internal'
    Get-MarketSegment 'A2_industry_ai_bridge'
    Get-MarketSegment 'C2_ai_native'
    Get-MarketSegment 'B1_high_tech_industry'
) | ForEach-Object {
    $segmentId = $_.id
    $count = @($records | Where-Object marketSegmentId -eq $segmentId).Count
    [pscustomobject][ordered]@{
        id = $_.id
        label = $_.label
        description = $_.description
        count = $count
        percentage = [math]::Round(($count * 100.0 / $records.Count), 1)
    }
}

$platformDefinitions = foreach ($platformId in $platformOrder) {
    $items = @($records | Where-Object primaryPlatformId -eq $platformId)
    if ($items.Count -eq 0) { continue }
    [pscustomobject][ordered]@{
        id = $platformId
        label = $items[0].primaryPlatform
        count = $items.Count
        percentage = [math]::Round(($items.Count * 100.0 / $records.Count), 1)
    }
}

$matrix = foreach ($segmentId in $segmentOrder) {
    $segmentLabel = ($segmentDefinitions | Where-Object id -eq $segmentId).label
    foreach ($platformId in $platformOrder) {
        $platformDefinition = $platformDefinitions | Where-Object id -eq $platformId
        if (-not $platformDefinition) { continue }
        [pscustomobject][ordered]@{
            marketSegmentId = $segmentId
            marketSegment = $segmentLabel
            primaryPlatformId = $platformId
            primaryPlatform = $platformDefinition.label
            count = @($records | Where-Object { $_.marketSegmentId -eq $segmentId -and $_.primaryPlatformId -eq $platformId }).Count
        }
    }
}

$result = [pscustomobject][ordered]@{
    schemaVersion = 1
    generatedAt = '2026-08-05'
    purpose = '按主记录平台与企业市场类型整理全部跨平台去重岗位；保留所有来源，不把首发平台与补证平台混为一谈。'
    sourceMasterCatalog = $MasterCatalog
    totals = [pscustomobject][ordered]@{
        canonicalJobs = $records.Count
        uniqueCanonicalIds = $uniqueIds.Count
        completeOrSubstantiveJd = @($records | Where-Object completeness -in @('complete', 'substantive')).Count
        activePublic = @($records | Where-Object listingStatus -eq 'active_public').Count
        actionEligible = @($records | Where-Object actionEligible -eq $true).Count
        blockedByStatus = @($records | Where-Object actionEligible -ne $true).Count
    }
    classificationRules = [pscustomobject][ordered]@{
        primaryPlatform = '以主记录jobBasics.platform归一化；跨平台补充来源另存sourcePlatforms与sourceUrls。'
        marketSegment = 'T1=A1；T2=A2+C1；T3=C2；H1=B1。高技术行业单列，不混入普通非互联网企业。'
        caveat = '分类描述企业与岗位市场位置，不代表岗位难度、薪资、适配性或当前在招状态。'
        listingStatusGate = '只有当前详情页直接核验为active_public的岗位可进入主攻、简历定制或投递队列；expired/closed/unavailable绝对拒绝，其余状态先复核。'
    }
    marketSegments = $segmentDefinitions
    primaryPlatforms = @($platformDefinitions)
    platformSegmentMatrix = @($matrix)
    records = $records
}

$jsonPath = Resolve-ProjectPath $OutputJson
$markdownPath = Resolve-ProjectPath $OutputMarkdown
[System.IO.File]::WriteAllText($jsonPath, ($result | ConvertTo-Json -Depth 20), $utf8NoBom)

$lines = New-Object System.Collections.Generic.List[string]
$lines.Add('# 岗位平台与企业类型分类总表')
$lines.Add('')
$lines.Add('> 日期：2026-08-05  ')
$lines.Add("> 口径：$($result.totals.canonicalJobs)条跨平台去重后的唯一岗位；主平台只计一次，补证平台与全部来源另行保留。")
$lines.Add('')
$lines.Add('## 总量与完整度')
$lines.Add('')
$lines.Add("- 唯一岗位：$($result.totals.canonicalJobs)")
$lines.Add("- 完整/实质JD：$($result.totals.completeOrSubstantiveJd)")
$lines.Add("- 明确公开在招：$($result.totals.activePublic)")
$lines.Add("- 可进入行动池：$($result.totals.actionEligible)")
$lines.Add("- 因状态未核验或已终止而阻断：$($result.totals.blockedByStatus)")
$lines.Add("- 重复canonicalId：$($result.totals.canonicalJobs - $result.totals.uniqueCanonicalIds)")
$lines.Add('')
$lines.Add('## 按企业市场类型')
$lines.Add('')
$lines.Add('| 分类 | 岗位数 | 占比 | 定义 |')
$lines.Add('|---|---:|---:|---|')
foreach ($segment in $segmentDefinitions) {
    $lines.Add("| $(Escape-Markdown $segment.label) | $($segment.count) | $($segment.percentage)% | $(Escape-Markdown $segment.description) |")
}
$lines.Add('')
$lines.Add('## 按主记录平台')
$lines.Add('')
$lines.Add('| 主平台 | 岗位数 | 占比 |')
$lines.Add('|---|---:|---:|')
foreach ($platform in $platformDefinitions) {
    $lines.Add("| $(Escape-Markdown $platform.label) | $($platform.count) | $($platform.percentage)% |")
}
$lines.Add('')
$lines.Add('## 平台 × 企业类型矩阵')
$lines.Add('')
$headerPlatforms = @($platformDefinitions | ForEach-Object { $_.label })
$lines.Add('| 企业类型 | ' + ($headerPlatforms -join ' | ') + ' | 合计 |')
$lines.Add('|---|' + (($headerPlatforms | ForEach-Object { '---:' }) -join '|') + '|---:|')
foreach ($segmentId in $segmentOrder) {
    $segment = $segmentDefinitions | Where-Object id -eq $segmentId
    $cells = foreach ($platform in $platformDefinitions) {
        ($matrix | Where-Object { $_.marketSegmentId -eq $segmentId -and $_.primaryPlatformId -eq $platform.id }).count
    }
    $lines.Add('| ' + (Escape-Markdown $segment.label) + ' | ' + ($cells -join ' | ') + " | $($segment.count) |")
}
$lines.Add('')
$lines.Add('## 按主平台查看全部岗位')

foreach ($platform in $platformDefinitions) {
    $platformRecords = @($records | Where-Object primaryPlatformId -eq $platform.id)
    $lines.Add('')
    $lines.Add("### $($platform.label)（$($platformRecords.Count)份）")
    $lines.Add('')
    $lines.Add('| 企业 | 岗位 | 企业类型 | 薪资 | 年限/学历 | 北京区位 | 状态 | JD层级 |')
    $lines.Add('|---|---|---|---:|---|---|---|---|')
    foreach ($record in $platformRecords) {
        $requirements = "$(Escape-Markdown $record.experience) / $(Escape-Markdown $record.education)"
        $location = "$(Escape-Markdown $record.district)·$(Escape-Markdown $record.subarea)"
        $lines.Add("| $(Escape-Markdown $record.company) | $(Escape-Markdown $record.title) | $(Escape-Markdown $record.marketSegment) | $(Escape-Markdown $record.salary) | $requirements | $location | $(Escape-Markdown $record.listingStatus) | $(Escape-Markdown $record.completeness) |")
    }
}

$lines.Add('')
$lines.Add('## 使用说明')
$lines.Add('')
$lines.Add('1. “主平台”用于回答岗位最初从哪里进入主库；如果同岗在其他平台出现，不新增岗位数。')
$lines.Add('2. JSON中的`sourcePlatforms`和`sourceUrls`保留跨平台补证，可用于登录后逐条复核。')
$lines.Add('3. 高技术行业挑战组不等于排除投递，而是从普通传统行业成功率判断中单独拿出。')
$lines.Add('4. 只有当前详情页核验为`active_public`的岗位可进入主攻、简历定制或投递队列。')
$lines.Add('5. `expired`、`closed`、`unavailable`永久阻断本次行动；`needs_login_verification`、`needs_live_verification`、`conflicted_snapshot`、`stale_snapshot`必须先复核。')
$lines.Add('6. 页面失效横幅和平台主岗位状态字段优先于残留JD、薪资、HR在线、招聘人数或沟通按钮。')

[System.IO.File]::WriteAllLines($markdownPath, $lines, $utf8NoBom)

[pscustomobject]@{
    jsonPath = $jsonPath
    markdownPath = $markdownPath
    records = $records.Count
    uniqueCanonicalIds = $uniqueIds.Count
    platformCount = $platformDefinitions.Count
    segmentCount = $segmentDefinitions.Count
}
