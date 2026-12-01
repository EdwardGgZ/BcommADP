#!/bin/bash
set -e

HOST_IP="${HOST_IP:-eaip-chn-slb-7006.bocomm.com}"
USER_CODE="${USER_CODE:-9743616}"
CALLER="${CALLER:-T0000008}"

if [ $# -lt 1 ]; then
    echo "用法: $0 <搜索关键词>"
    exit 1
fi

keyword="$*"
url="http://${HOST_IP}/ELLM.ELLM-AICODE.V-1.0/searchKnowledgeStandard.do"

cat > /tmp/knowledge_req.txt <<EOF
REQ_MESSAGE={
  "REQ_HEAD": {
    "TRANS_PROCESS": "searchKnowledgeStandard",
    "TRAN_ID": ""
  },
  "REQ_BODY": {
    "param": {
      "keyword": "${keyword}",
      "userCode": "${USER_CODE}",
      "searchType": "0",
      "textTopN": 7,
      "vectorTopN": 10,
      "attachFlag": 1,
      "caller": "${CALLER}",
      "rerankFlag": 1,
      "rerankTopN": 10,
      "rerankRuleCode": "RR0005",
      "spaceCodeList": ["SP0999999"],
      "qaType": [0, 1],
      "vectorMinScore": 0.54
    }
  }
}
EOF

curl -s -X POST "$url" -H "Content-Type: application/x-www-form-urlencoded" -d @/tmp/knowledge_req.txt
