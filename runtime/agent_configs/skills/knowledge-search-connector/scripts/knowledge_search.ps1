param(
    [Parameter(Mandatory=$true, Position=0)]
    [string]$Keyword
)

$HostIp = if ($env:HOST_IP) { $env:HOST_IP } else { "eaip-chn-slb-7006.bocomm.com" }
$UserCode = if ($env:USER_CODE) { $env:USER_CODE } else { "9743616" }
$Caller = if ($env:CALLER) { $env:CALLER } else { "T0000008" }

$url = "http://${HostIp}/ELLM.ELLM-AICODE.V-1.0/searchKnowledgeStandard.do"

$body = @"
REQ_MESSAGE={
  "REQ_HEAD": {
    "TRANS_PROCESS": "searchKnowledgeStandard",
    "TRAN_ID": ""
  },
  "REQ_BODY": {
    "param": {
      "keyword": "${Keyword}",
      "userCode": "${UserCode}",
      "searchType": "0",
      "textTopN": 7,
      "vectorTopN": 10,
      "attachFlag": 1,
      "caller": "${Caller}",
      "rerankFlag": 1,
      "rerankTopN": 10,
      "rerankRuleCode": "RR0005",
      "spaceCodeList": ["SP0999999"],
      "qaType": [0, 1],
      "vectorMinScore": 0.54
    }
  }
}
"@

$tempFile = Join-Path $env:TEMP "knowledge_req.txt"
[System.IO.File]::WriteAllText($tempFile, $body, [System.Text.UTF8Encoding]::new($false))

curl.exe -s -X POST $url -H "Content-Type: application/x-www-form-urlencoded" -d "@$tempFile"
