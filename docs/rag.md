# 轻量级 RAG 系统改造方案

## 1. 目标

将当前：

```text
SQLite + Chroma
```

升级为：

```text
PostgreSQL + pgvector
```

第一阶段暂不引入 Redis、Elasticsearch、MinIO、Qdrant 等额外组件。

目标：

* 统一业务数据和向量数据
* 支持向量检索
* 支持关键词检索
* 支持 Hybrid Search
* 支持后续加入 Reranker
* 保留未来拆分 Elasticsearch / Qdrant / Redis 的能力
* 尽量保持部署简单

---

# 2. 整体架构

```text
                    FastAPI / Backend
                           │
          ┌────────────────┼────────────────┐
          │                │                │
          ↓                ↓                ↓
     PostgreSQL       Document Parser      LLM
          │
          │
   ┌──────┴───────────────────────────┐
   │                                  │
   ↓                                  ↓
业务数据                            RAG 数据
                                    │
                         ┌───────────┼───────────┐
                         ↓           ↓           ↓
                      Content     Metadata    Embedding
                         │                       │
                  PostgreSQL FTS              pgvector
                         │                       │
                         └───────────┬───────────┘
                                     ↓
                               Hybrid Search
                                     ↓
                                  Reranker
                                     ↓
                                   Top K
                                     ↓
                                    LLM
```

---

# 3. 技术栈

后端：

```text
FastAPI
SQLAlchemy
PostgreSQL
pgvector
```

RAG：

```text
Embedding Model
PostgreSQL Full Text Search
pgvector
Reranker（第二阶段加入）
LLM
```

文件：

第一阶段：

```text
本地文件系统
```

例如：

```text
data/
└── knowledge_base/
    └── {kb_id}/
        └── {document_id}/
            └── source.pdf
```

以后有分布式需求时再切：

```text
MinIO / S3
```

---

# 4. 核心数据模型

至少建立以下表：

```text
knowledge_bases
documents
chunks
conversations
messages
retrieval_logs
```

---

## 4.1 knowledge_bases

```text
knowledge_bases

id
name
description
embedding_model
created_at
updated_at
```

示例：

```text
id: kb_001
name: 企业制度知识库
embedding_model: bge-m3
```

---

## 4.2 documents

```text
documents

id
knowledge_base_id

filename
file_path
file_type
file_size

parse_status
embedding_status

chunk_count

created_at
updated_at
```

状态建议：

```text
parse_status:

pending
processing
completed
failed
```

---

## 4.3 chunks

这是整个 RAG 系统最重要的表。

```text
chunks

id

knowledge_base_id
document_id

chunk_index

content

page_no
token_count

metadata

embedding

created_at
updated_at
```

其中：

```text
metadata
```

使用：

```text
JSONB
```

例如：

```json
{
  "title": "员工请假制度",
  "section": "第三章",
  "page": 12,
  "source": "employee_policy.pdf"
}
```

embedding 使用：

```text
vector(N)
```

例如：

```text
vector(1024)
```

具体维度跟 embedding 模型一致。

---

# 5. Chunk 设计

不要把整个文档直接 embedding。

流程：

```text
Document
   ↓
Parser
   ↓
文本
   ↓
Chunking
   ↓
Chunk
   ↓
Embedding
   ↓
PostgreSQL
```

建议初始参数：

```text
chunk size：

500～800 tokens

overlap：

50～100 tokens
```

每个 chunk 必须有稳定的：

```text
chunk_id
document_id
knowledge_base_id
chunk_index
```

---

# 6. Embedding

流程：

```text
chunk.content
      ↓
Embedding Model
      ↓
vector
      ↓
chunks.embedding
```

例如：

```text
chunk:

“员工年假按照工作年限计算……”
```

转换：

```text
[0.12, -0.41, 0.83, ...]
```

然后写入 PostgreSQL。

---

# 7. Vector Search

使用：

```text
pgvector
```

第一阶段可以直接：

```text
Query
  ↓
Embedding
  ↓
Cosine Similarity
  ↓
Top 20
```

例如：

```text
vector_top_k = 20
```

后续数据量增大后建立：

```text
HNSW Index
```

---

# 8. Keyword Search

不要只使用向量搜索。

同时建立：

```text
PostgreSQL Full Text Search
```

流程：

```text
Query
  ↓
关键词搜索
  ↓
Top 20
```

这样：

```text
“HbA1c”
“GB/T 1234”
“员工编号 A1024”
```

这类精确内容不会完全依赖 embedding。

---

# 9. Hybrid Search

最终 Retrieval：

```text
                 Query
                   │
         ┌─────────┴─────────┐
         ↓                   ↓
   Vector Search        Keyword Search
         │                   │
      Top 20               Top 20
         │                   │
         └─────────┬─────────┘
                   ↓
                 Fusion
                   ↓
                Top 20
```

第一版可以简单使用：

```text
final_score =
vector_score * 0.7
+
keyword_score * 0.3
```

后续再升级成：

```text
RRF
```

或者其他融合算法。

---

# 10. Reranker

第二阶段加入。

流程：

```text
Hybrid Search
      ↓
Top 20
      ↓
Reranker
      ↓
Top 5
      ↓
LLM
```

建议：

```text
retrieve_top_k = 20

rerank_top_k = 5
```

不要：

```text
Vector Search
↓
直接 Top 5
↓
LLM
```

推荐：

```text
先扩大召回
↓
再精排
```

---

# 11. Retrieval Result

统一定义一个检索结果结构：

```json
{
  "chunk_id": "xxx",
  "document_id": "xxx",
  "content": "...",

  "vector_score": 0.82,
  "keyword_score": 0.65,
  "fusion_score": 0.77,
  "rerank_score": 0.91,

  "metadata": {
    "page": 12,
    "source": "xxx.pdf"
  }
}
```

以后调试检索效果时非常重要。

---

# 12. Retrieval Log

建议从第一版就建立：

```text
retrieval_logs
```

字段：

```text
id

query

knowledge_base_id

retrieved_chunk_ids

vector_results
keyword_results
rerank_results

latency_ms

created_at
```

目的：

以后出现：

```text
为什么没搜到？
为什么搜错？
为什么这个 chunk 排第一？
```

可以直接分析。

---

# 13. 问答流程

最终完整流程：

```text
用户问题
   ↓
Query Preprocess
   ↓
Embedding
   ↓
┌───────────────────────┐
│                       │
↓                       ↓
Vector Search       Keyword Search
│                       │
└──────────┬────────────┘
           ↓
        Fusion
           ↓
         Top 20
           ↓
        Reranker
           ↓
         Top 5
           ↓
      Context Builder
           ↓
          LLM
           ↓
         Answer
           ↓
       Citation
```

---

# 14. Citation

回答必须保存：

```text
answer
+
source chunks
```

例如：

```json
{
  "answer": "员工年假根据工作年限确定。",
  "sources": [
    {
      "document_id": "doc_001",
      "chunk_id": "chunk_032",
      "page": 12
    }
  ]
}
```

以后前端可以展示：

```text
来源：
《员工手册》第 12 页
```

---

# 15. 第一阶段不要加入的东西

暂时不要：

```text
Redis
Elasticsearch
Qdrant
Milvus
MinIO
Kafka
Celery
```

理由：

当前阶段会显著增加：

```text
部署复杂度
维护成本
数据一致性问题
Debug 成本
```

但不会明显提高你的核心 RAG 能力。

---

# 16. 什么时候加入 Redis

出现以下情况再引入：

```text
大量文档同时上传
多个 Worker
后台任务队列
任务失败重试
任务优先级
分布式处理
```

架构升级：

```text
API
 │
 ↓
Redis Queue
 │
 ├── Parser Worker
 ├── Embedding Worker
 └── Index Worker
```

---

# 17. 什么时候拆向量数据库

如果未来达到：

```text
几百万 / 千万级 chunk

复杂 metadata filter

大量并发检索

需要独立扩展检索节点
```

再升级：

```text
PostgreSQL
   │
   └── 业务数据

Qdrant / Elasticsearch / Infinity
   │
   └── Chunk + Vector + Search
```

此时数据库结构不用大改。

只需要把：

```text
Retriever
```

抽象出来。

---

# 18. 代码层必须提前抽象

建议定义接口：

```text
DocumentRepository

ChunkRepository

VectorStore

KeywordRetriever

Retriever

Reranker

EmbeddingProvider

LLMProvider
```

例如：

```python
class VectorStore:

    def add_chunks(self, chunks):
        ...

    def search(self, vector, top_k):
        ...

    def delete_document(self, document_id):
        ...
```

第一版实现：

```text
PgVectorStore
```

以后可以直接替换：

```text
QdrantVectorStore

ElasticsearchVectorStore

InfinityVectorStore
```

业务代码不用改。

---

# 19. 推荐项目目录

```text
app/

├── api/
│
├── models/
│   ├── knowledge_base.py
│   ├── document.py
│   ├── chunk.py
│   └── conversation.py
│
├── repositories/
│   ├── document_repository.py
│   └── chunk_repository.py
│
├── rag/
│   │
│   ├── parser/
│   │
│   ├── chunker/
│   │
│   ├── embedding/
│   │
│   ├── retrieval/
│   │   ├── vector.py
│   │   ├── keyword.py
│   │   └── hybrid.py
│   │
│   ├── reranker/
│   │
│   └── pipeline.py
│
├── llm/
│
└── services/
```

---

# 20. 最终目标架构

第一版：

```text
FastAPI
   │
   ├── PostgreSQL
   │      ├── Business Data
   │      ├── Chunk
   │      ├── FTS
   │      └── pgvector
   │
   ├── Local Storage
   │
   ├── Embedding Model
   │
   ├── Reranker
   │
   └── LLM
```

核心原则：

```text
轻量部署
+
Chunk 一级化
+
Vector Search
+
Keyword Search
+
Hybrid Search
+
Rerank
+
Citation
+
Retrieval Log
+
组件接口抽象
```

## 实施顺序

按以下顺序开发：

```text
1. SQLite → PostgreSQL

2. 建立：
   knowledge_bases
   documents
   chunks

3. Chroma → pgvector

4. 完成 Vector Search

5. 加 PostgreSQL Full Text Search

6. 实现 Hybrid Search

7. 加 Reranker

8. 加 Citation

9. 加 Retrieval Log

10. 最后再优化异步任务和分布式
```

第一版做到第 8 步，就已经是一套比较完整、同时仍然很轻量的 RAG 系统。
