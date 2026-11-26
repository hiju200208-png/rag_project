# STEP 05-A 로컬 검증 및 승인 단위

## 기준선과 격리 생성물

| 환경 | 코드 | 데이터 | 검증 범위 |
| --- | --- | --- | --- |
| 기존 제출 폴더 | main 41b31ce | 1,824개, c1e096e32a60, 색인 생성 당시 Git 3ee22b6 | PDF 4종, 청크·BM25·Chroma ID 및 지문 |
| 일치 데이터의 순수 main | 41b31ce Git archive | 복사한 1,836개, eb40072bd2dd | archive 코드로 PDF와 읽기 전용 색인 검사 |
| 계측형 A | readiness 브랜치 | 1,836개, eb40072bd2dd | B_hybrid, gpt-6-luna, text-embedding-3-small, v1 |

두 원본은 PDF 4종과 v1 프롬프트의 파일 SHA가 일치한다. 제출 폴더 Git에는 기존 미추적 테스트 임시 폴더가 있고 추적 변경은 없었다. 기존 파일은 그대로 보존했다. 산출물 SHA는 results/scratch/step05-baseline-identity.json, archive 실행 증빙은 results/scratch/step05-matched-main/offline-identity.json에 있다. 실행 중인 제출 서버의 환경은 관측하지 않았다.

Chroma 클라이언트가 색인을 연 뒤 개발 환경과 격리 복제본의 SQLite 파일 바이트 해시가 같은 값으로 바뀌었다. 최초 해시는 사전 점검 기록에 보존했다. 두 SQLite의 색인 관련 9개 테이블, 1,836개 ID와 지문이 일치했고 벡터 바이너리·BM25·캐시·Corpus의 바이트 해시는 유지됐다. 제출 폴더의 파일 해시는 모두 유지됐다. 생성·재색인 호출은 실행하지 않았다.

순수 main archive를 별도 터미널에서 실행할 때는 다음을 사용한다. 확장 Manifest 기능이 없는 버전이며 계측형 A와 지연 범위를 구분한다. 승인된 키는 환경에 미리 주입한다.

```powershell
$root = 'C:/dev/rag_project'
$python = Join-Path $root '.venv/Scripts/python.exe'
$env:RAG_INDEX_BACKEND = 'chroma'
$env:AGENT_LOG_SINK = 'file'
$env:AGENT_LOG_PATH = "$root/results/scratch/step05-paid-pure/agent.jsonl"
$env:GIT_COMMIT_SHA = '41b31ce6123aa2478f65c772173bdf28cab42d6a'
Push-Location "$root/results/scratch/step05-matched-main"
try {
    & $python -B -m uvicorn src.api:app --host 127.0.0.1 --port 8010
} finally {
    Pop-Location
}
```

## SDK와 Deadline

과거 47쌍을 포함해 현재 확인된 62쌍은 버전 1, 요청 ID 없음, 연결된 API 기록과 SDK 이벤트 없음이다. 격리한 기존 API 테스트에서도 답변 경로를 Mock한 7건이 같은 0 SDK 이벤트 형태를 남겼다. 과거 각 행이 어떤 테스트에서 기록됐는지는 입증할 수 없다. 실제 평가에는 사용할 수 없다.

공식 invoke 경로에서 실제 로컬 검색과 생성은 유지한 채 SDK HTTP 전송만 MockTransport로 교체했다. 공개 3문항에서 임베딩과 최초 생성 각각 3콜, provider ID, 요청·invocation ID 및 공식 Usage 일치를 확인했다. 기존 테스트로 Rerank, 교정, 파일·Supabase flush와 오류를 확인했다. UI 문항 생성기 qgen은 공식 invoke 평가 범위 밖이다.

관측한 SDK read timeout은 질의 임베딩 8초와 생성 25초다. Rerank 설정은 15초다. 질의 임베딩 SDK 재시도 1회, 생성·Rerank SDK 재시도 0회다. 생성의 기존 선택 호출 시작 제한은 답변 시작 후 25초다. 공통 request_budget의 잔여 시간은 SDK timeout에 아직 반영되지 않는다. Runner의 60초는 HTTP 재시도와 전송 시간을 포함한다.

#86 확정 0f00910 기준으로 answer.answer()의 Context 선택 직후와 실제 SDK 직전에 연결한다. 초기·교정·재확인별 실제 압축 결과와 전체 프롬프트 해시를 같은 ordinal에 기록한다. 선택 호출 직전에 request_budget으로 남은 시간과 전송 여유를 계산하고 SDK 옵션과 대조한다. grounding_review는 검토된 원자 근거가 있는 주장만 담당하고 같은 검사를 기존 검증기에서 반복하지 않는다. 검토되지 않은 주장은 기존 경로에 남긴다. 인용 보충·정렬 이후 request_log가 최종 AgentResult의 ID를 기록한다. #86 최신본을 전달받은 뒤 연결한다.

## 승인 A · 최소 계측 Smoke

DEV-03 단일 사양, DEV-07 두 모델의 별도 근거, DEV-09 정당한 보류를 순서대로 실행한다. 승인 후 관측형 A를 별도 터미널에서 시작한다.

```powershell
Set-Location C:/dev/rag_project
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$logs = Join-Path (Resolve-Path results/scratch) 'step05-paid-a'
New-Item -ItemType Directory -Path $logs -ErrorAction Stop | Out-Null
$env:AGENT_LOG_PATH = Join-Path $logs 'agent.jsonl'
$env:AGENT_LOG_SINK = 'file'
$env:RAG_INDEX_BACKEND = 'chroma'
$env:RAG_RUNTIME_MANIFEST = '1'
Remove-Item Env:GIT_COMMIT_SHA -ErrorAction SilentlyContinue
& $python -B -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

다른 터미널에서 실행한다. 이 함수는 아래 B·D에서도 사용한다. 요청의 Usage를 판정할 수 없으면 다음 실행을 중단한다. 각 서버는 비교용으로 분리된 로그 경로를 사용한다.

```powershell
Set-Location C:/dev/rag_project
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$qset = 'data/questions_readiness_dev_v2.json'
$script:Step05RunPaths = @{}
function Invoke-AuditedStage($endpoint, $config, $tag, $logs, $qid) {
    $only = @()
    if ($qid) { $only = @('--only', $qid) }
    $before = @(Get-ChildItem results/eval_runs -Filter '*.jsonl' | ForEach-Object FullName)
    & $python -m src.evaluation.run --endpoint $endpoint --config $config --llm gpt-6-luna --questions $qset --verify-runtime --note $tag @only
    if ($LASTEXITCODE) { throw "HOLD runtime or Runner $tag" }
    $found = @(Get-ChildItem results/eval_runs -Filter "*$tag.jsonl" | Where-Object { $_.FullName -notin $before })
    if ($found.Count -ne 1) { throw "HOLD missing or ambiguous Runner record $tag" }
    $run = $found[0]
    $rows = @(Get-Content -LiteralPath $run.FullName | ForEach-Object { ConvertFrom-Json -InputObject $_ })
    if (@($rows | Where-Object { $_.kind -ne 'ok' -or $_.contract_fail }).Count) {
        throw "HOLD Runner response or contract failure $tag"
    }
    $manifest = Get-Content -LiteralPath $run.FullName.Replace('.jsonl','.summary.json') -Raw | ConvertFrom-Json
    if ($manifest.runtime_verification -ne 'verified') { throw "HOLD runtime drift $tag" }
    & $python -m src.ops.usage_audit_check --journal "$logs/usage_audit.jsonl" --api-log "$logs/agent.jsonl"
    if ($LASTEXITCODE) { throw "HOLD audit reconciliation $tag" }
    $eff = "$logs/$tag.efficiency.json"
    & $python -m src.evaluation.efficiency --run $run.FullName --journal "$logs/usage_audit.jsonl" --agent "$logs/agent.jsonl" --output $eff
    if ($LASTEXITCODE) { throw "HOLD missing efficiency proof $tag" }
    $report = Get-Content -LiteralPath $eff -Raw | ConvertFrom-Json
    $requests = @($report.requests.PSObject.Properties | ForEach-Object Value)
    if ($requests.Count -ne $(if ($qid) { 1 } else { 10 })) { throw "HOLD incomplete request scope $tag" }
    foreach ($r in $requests) {
        $calls = @($r.stages.PSObject.Properties | ForEach-Object { $_.Value.calls } | Where-Object { $null -ne $_ })
        if ($r.kind -ne 'ok' -or $r.official_matches_agent -ne $true -or !$r.stage_attribution_complete -or
            $null -eq $r.actual_sdk_tokens -or @($calls | Where-Object { !$_.provider_request_id }).Count) {
            throw "HOLD SDK evidence missing or inconsistent $tag"
        }
        if ($qid -and ($r.stages.question_embedding.observed_calls -lt 1 -or $r.stages.initial.observed_calls -ne 1)) {
            throw "HOLD expected SDK boundaries absent $tag"
        }
    }
    $script:Step05RunPaths[$tag] = $run.FullName
}
foreach ($qid in 'DEV-03','DEV-07','DEV-09') {
    Invoke-AuditedStage 'http://127.0.0.1:8000' 'B_hybrid' "step05a-$qid" 'results/scratch/step05-paid-a' $qid
}
```

3 Runner 요청, 최초 임베딩·생성 각 최대 3콜, 교정 0~6콜이다. HTTP 재시도 없이 호출당 입력 2,000~6,000 및 출력 100~2,000 토큰 가정에서 생성 USD 0.00075~0.0144다. 질의당 20~120토큰 가정의 임베딩은 약 USD 0.0000012~0.0000072다. 조건부 HTTP 재시도까지 최대 6서버 시도이며 내부 SDK 재시도는 별도다.

## 승인 B · 단독 후보 비교

기준 10문항과 B·C·D·E 각각 10문항으로 최대 50회다. 같다고 검증된 기준선만 재사용한다. 기본값은 유지한다. A와 E는 실행 가능하다. B Context Packing과 D grounding_review는 각각 아래 오프라인 명령으로 실행하며 실제 invoke 연결은 #86 확정 이후다. C 실행은 승인 C의 색인이 필요하다.

```powershell
& $python -m src.evaluation.context_replay --questions $qset --rankings $approvedPublicDevRanking --reviewed-links data/structure_review.json --output results/scratch/step05b-packing.json
& $python -m pytest -q tests/test_grounding_review.py tests/test_operating_efficiency.py -k 'grounding or typed'
Invoke-AuditedStage 'http://127.0.0.1:8000' 'B_hybrid' 'step05b-A' $baselineLogs
```

E 서버는 같은 A 방식으로 환경과 별도 로그 디렉터리를 설정한다. 분해와 Adaptive 중 하나를 택해 아래 설정을 변경한다. Rerank는 아래 대안으로 실행하며 Runner에 실제 검색 이름을 적용한다.

```powershell
& $python -B -c "from src.common import config; config.RETRIEVAL['B_hybrid']['query_decomposition']=True; import uvicorn; uvicorn.run('src.api:app',host='127.0.0.1',port=8001)"
# 또는 Adaptive
# & $python -B -c "from src.common import config; config.RETRIEVAL['B_hybrid']['adaptive_retrieval']=True; import uvicorn; uvicorn.run('src.api:app',host='127.0.0.1',port=8001)"
# 또는 Rerank. 평가기의 config 인자도 C_rerank
# & $python -B -c "from src.common import config; config.AGENT_RETRIEVAL_CONFIG='C_rerank'; import uvicorn; uvicorn.run('src.api:app',host='127.0.0.1',port=8001)"
# 실행 터미널
Invoke-AuditedStage 'http://127.0.0.1:8001' 'B_hybrid' 'step05b-E-decomposition' $candidateLogs
```

첫 시도 임베딩·최초 생성 각 최대 50회, 교정 0~100회, E Rerank 0~10회다. Standard 가정에서 생성·Rerank USD 0.0125~0.256, 질의 약 USD 0.00002~0.00012다. E의 다른 프로필을 추가하면 프로필당 10문항 승인이 필요하다.

## 승인 C · 격리 후보 색인

1,966청크의 1,913개 고유 텍스트 중 1,737개가 캐시에 있고 176개가 미캐시다. 공개 근거 앵커 10개는 전체 청크와 출처 메타데이터가 동일하다. 오류 표 분리 부모 46개의 내용과 범위를 검증했다. 후보 전용 G03는 원본과 분리한 results/scratch/step05-candidate-c에서 검증했으며 초안 상태다. 후보 실험의 근거는 원문·페이지·모델·조건·사실 기준으로 대응시킨다. DEV-01의 과거 랭킹은 비교 불가 상태를 유지한다.

```powershell
@'
import shutil
from pathlib import Path
from src.retrieval import indexing
from src.retrieval.corpus import index_text, load_chunks
from src.retrieval.embedding import CACHE_PATH, EmbeddingCache, _key
chunks = Path("results/scratch/step03-chunk-candidate/chunks.jsonl").resolve()
out = Path("results/scratch/step05-candidate-c/index").resolve()
out.mkdir(exist_ok=False)
cache_file = out / "embedding_cache.npz"
shutil.copyfile(CACHE_PATH, cache_file)
cache = EmbeddingCache(cache_file)
keys = {_key(index_text(c)) for c in load_chunks(chunks)}
assert sum(cache.get(key) is None for key in keys) == 176
result = indexing.build(chunks_path=chunks, bm25_path=out/"bm25.pkl",
                        vector_path=out/"chroma", manifest_path=out/"manifest.json",
                        lock_path=out/".build.lock", cache=cache)
assert result["chunks"] == 1966 and result["embedded_now"] == 176
'@ | & $python -B -
```

C의 실행은 별도 로그·Manifest 환경에서 8002 포트로 시작한다. Runner에서는 `Invoke-AuditedStage 'http://127.0.0.1:8002' 'B_hybrid' 'step05b-C' $chunkLogs`를 사용한다.

```powershell
@'
from pathlib import Path
from src.common import config
candidate = Path("results/scratch/step05-candidate-c").resolve()
config.CHUNKS_PATH = Path("results/scratch/step03-chunk-candidate/chunks.jsonl").resolve()
config.INDEX_DIR = candidate / "index"
config.BM25["path"] = config.INDEX_DIR / "bm25.pkl"
config.VECTOR_STORE["path"] = config.INDEX_DIR / "chroma"
from src.data import structure_g03
structure_g03.OUT_PATH = candidate / "g03_footnote_bundle.json"
import uvicorn
uvicorn.run("src.api:app", host="127.0.0.1", port=8002)
'@ | & $python -B -
```

invoke 0회, 신규 임베딩 176텍스트·첫 시도 3배치다. 94,224 UTF-8 바이트를 토큰 상한으로 사용한 추정은 USD 0.00189 이하다.

## 승인 D · 확정 통합 후보 평가

#86 통합과 단독 후보 채택 이후 기준·후보 각각 10문항×2회다. 아래는 통합 서버가 실제로 B_hybrid이며 8003 포트를 사용할 때의 명령이다. 로그를 재검증할 수 없으면 중단한다.

```powershell
foreach ($n in 1,2) {
    Invoke-AuditedStage 'http://127.0.0.1:8000' 'B_hybrid' "step05d-base-$n" $baselineLogs
    Invoke-AuditedStage 'http://127.0.0.1:8003' 'B_hybrid' "step05d-integrated-$n" $integratedLogs
}
$combined = 'results/scratch/step05-paid-d-combined'
New-Item -ItemType Directory -Path $combined -ErrorAction Stop | Out-Null
foreach ($file in 'usage_audit.jsonl','agent.jsonl') {
    Get-Content -LiteralPath "$baselineLogs/$file","$integratedLogs/$file" |
        Set-Content -LiteralPath "$combined/$file" -Encoding utf8NoBOM
}
$runs = @('step05d-base-1','step05d-base-2','step05d-integrated-1','step05d-integrated-2') |
    ForEach-Object { $script:Step05RunPaths[$_] }
& $python -m src.evaluation.readiness --questions $qset --corpus data/processed/chunks.jsonl --usage-journal "$combined/usage_audit.jsonl" --api-log "$combined/agent.jsonl" @runs
```

40 Runner 요청, 최초 임베딩·생성 각 최대 40회, 현재 경로 기준 교정 0~80회다. 생성 USD 0.010~0.192, 질의 USD 0.000016~0.000096 추정이다. HTTP·SDK 재시도와 #86 재확인·최종 Rerank 상한은 별도로 승인한다. 위 readiness 명령은 양쪽에 1,836개 코퍼스를 사용한다는 조건이다. 다른 Corpus 또는 설정의 결과는 통제된 별도 비교로 기록하며 기존 Gate는 HOLD를 유지한다.

비용은 STEP 04에서 확인한 [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) 및 [임베딩](https://developers.openai.com/api/docs/models/text-embedding-3-small) Standard 공개 단가를 사용했다. A 3 + B 50 + D 40 = 93회다. 이번 STEP에서는 유료 API와 후보 색인 생성이 실행되지 않았다.
