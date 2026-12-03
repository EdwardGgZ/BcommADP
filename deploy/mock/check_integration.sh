#!/usr/bin/env bash
# Mock 接入后的端到端功能检查。只读，不修改数据。
set -u

BASE="${BASE:-http://127.0.0.1:8012}"
PASS=0
FAIL=0

check() {
  local name="$1" path="$2" expect="${3:-200}"
  local code
  code=$(curl -s -o /tmp/mock_check_body -w '%{http_code}' "$BASE$path")
  if [ "$code" = "$expect" ]; then
    printf '  [OK]   %-42s %s\n' "$name" "$code"
    PASS=$((PASS + 1))
  else
    printf '  [FAIL] %-42s %s (期望 %s)\n' "$name" "$code" "$expect"
    head -c 200 /tmp/mock_check_body
    echo
    FAIL=$((FAIL + 1))
  fi
}

echo '=== 1. SDK 原生能力 ==='
check 'Agent 列表'          '/api/manage/agents?limit=10'
check 'Session 列表'        '/api/sessions?limit=10&offset=0'
check 'Tool 列表'           '/api/manage/tools'
check 'Skill 列表'          '/api/manage/skills'
check 'Model 列表'          '/api/manage/model-items?limit=10&offset=0'
check '本地工具列表'        '/api/manage/local-tools'
check '意图配置'            '/api/manage/intents/tree'
check '运行时配置状态'      '/api/config/status'

echo '=== 2. 平台产品能力门面 ==='
check '能力开关'            '/api/platform/capabilities'
check '凭证列表'            '/api/credential/'
check '凭证类型 schema'     '/api/credential/schemas'
check 'ELLM 模型列表'       '/api/ellm-models'
check '知识库列表'          '/api/knowledge_bases/'
check '知识库嵌入模型'      '/api/knowledge_bases/embedding_models'
check 'Skill 列表'          '/api/skill'
check 'MCP 列表'            '/api/mcps'
check 'Skill Hub 目录'      '/api/hub/skill'
check 'Skill Hub 卡片'      '/api/hub/skill/jiaoxin/cards'
check '定时任务列表'        '/api/schedule/'
check '操作日志'            '/api/agent/operation-logs'
check 'Workspace 文件'      '/api/workspace/files'
check '文件限额'            '/api/files/limits'
check 'TTS 模型'            '/api/tts-model/'
check 'Agent 知识库配置'    '/api/agents/chat_assistant/cross-search-config'
check 'Agent 记忆配置'      '/api/memory/config/chat_assistant'

echo '=== 3. Mock 服务健康检查 ==='
for svc in 'faq:9400' 'ellm:9200' 'guwp:9300'; do
  name=${svc%%:*}
  port=${svc##*:}
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/healthz" 2>/dev/null || true)
  if [ "$code" = "200" ]; then
    printf '  [OK]   %-42s %s\n' "$name healthz" "$code"
    PASS=$((PASS + 1))
  else
    printf '  [FAIL] %-42s %s\n' "$name healthz" "$code"
    FAIL=$((FAIL + 1))
  fi
done

echo
echo "结果: PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]
