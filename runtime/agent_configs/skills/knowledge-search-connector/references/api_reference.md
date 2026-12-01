# 知识服务平台检索接口 - 简化版

> 基于原始接口文档精简，保留核心必传参数

## 请求头 (Headers)

```
Content-Type: application/x-www-form-urlencoded
```

## 请求参数

### 必填参数

| 参数名 | 类型 | 说明 | 示例值 |
|--------|------|------|--------|
| keyword | String | 检索的关键字 | "如何办理信用卡" |
| userCode | String | 用户编码 | "9501173" |
| searchType | String | 检索类型 | "0"=混合检索, "1"=全文, "2"=向量 |
| caller | String | 调用方标识 | "P2024104" |
| spaceCodeList | List<String> | 知识空间ID列表 | ["SP0999999"] |

### 可选参数（常用）

| 参数名 | 类型 | 默认值 | 说明 | 示例值 |
|--------|------|--------|------|--------|
| textTopN | Integer | 3 | 全文召回数量（最大100） | 7 |
| vectorTopN | Integer | 5 | 向量召回数量（最大100） | 10 |
| attachFlag | Integer | 1 | 是否检索附件（0不召回，1召回） | 1 |
| rerankFlag | Integer | 0 | 是否开启精排（0否，1是） | 1 |
| rerankTopN | Integer | 10 | 精排召回数量 | 10 |
| rerankRuleCode | String | RR0005 | 精排规则码 | "RR0005"=Qwen重排 |
| qaType | List<Integer> | [0,1] | QA类型（0=Faq, 1=QP, 2=图谱） | [0,1] |
| vectorMinScore | Double | 0.54 | 向量查询阈值（0-1） | 0.54 |

## 请求体结构

```json
{
  "REQ_HEAD": {
    "TRANS_PROCESS": "searchKnowledgeStandard",
    "TRAN_ID": ""
  },
  "REQ_BODY": {
    "param": {
      "keyword": "用户查询内容",
      "userCode": "9501173",
      "searchType": "0",
      "textTopN": 7,
      "vectorTopN": 10,
      "attachFlag": 1,
      "caller": "P2024104",
      "rerankFlag": 1,
      "rerankTopN": 10,
      "rerankRuleCode": "RR0005",
      "spaceCodeList": ["SP0999999"],
      "qaType": [0, 1],
      "vectorMinScore": 0.54
    }
  }
}
```

## 响应参数

### 精排结果列表 (rerankResultList)

| 参数名 | 类型 | 说明 |
|--------|------|------|
| content | String | 检索内容 |
| score | Double | 相似度分数 |
| rerankScore | Double | 精排分数 |
| paraTitle | String | 切片标题 |
| fileName | String | 文档名 |
| sourceOrgId | String | 知识来源机构ID |
| qaType | String | QA类型（FAQ/QP/TRIPLES） |
| fromAttachment | Boolean | 是否来源于附件 |

### 全文结果列表 (textGroupList)

| 参数名 | 类型 | 说明 |
|--------|------|------|
| content | String | 检索内容 |
| score | Double | 相似度分数 |
| paraTitle | String | 切片标题 |
| fileName | String | 文档名 |

### 向量结果列表 (vectorGroupList)

| 参数名 | 类型 | 说明 |
|--------|------|------|
| content | String | 检索内容 |
| score | Double | 相似度分数 |
| paraTitle | String | 切片标题 |
| fileName | String | 文档名 |

## 响应示例

```json
{
  "RSP_HEAD": {
    "TRAN_SUCCESS": "1",
    "TRACE_NO": "xxx"
  },
  "RSP_BODY": {
    "result": {
      "rerankResultList": [
        {
          "content": "信用卡办理流程：...",
          "score": 0.95,
          "rerankScore": 0.92,
          "paraTitle": "信用卡业务办理指南",
          "fileName": "信用卡产品手册.pdf",
          "sourceOrgId": "-1.0.1000000002.1000027103.5000002477",
          "qaType": "FAQ",
          "fromAttachment": false
        }
      ]
    }
  }
}
```

## Postman 调用示例

**URL**: `http://12.244.167.46/ELLM.ELLM-AICODE.V-1.0/searchKnowledgeStandard.do`

**Headers**:

```
Content-Type: application/x-www-form-urlencoded
```

**Body (x-www-form-urlencoded)**:
```
REQ_MESSAGE={"REQ_HEAD":{"TRANS_PROCESS":"searchKnowledgeStandard","TRAN_ID":""},"REQ_BODY":{"param":{"keyword":"你的查询内容","userCode":"9501173","searchType":"0","textTopN":7,"vectorTopN":10,"attachFlag":1,"caller":"P2024104","rerankFlag":1,"rerankTopN":10,"rerankRuleCode":"RR0005","spaceCodeList":["SP0999999"],"qaType":[0,1],"vectorMinScore":0.54}}}
```