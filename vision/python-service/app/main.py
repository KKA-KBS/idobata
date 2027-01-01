from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import List, Dict, Optional, Any, Union
import hmac
import os
import numpy as np
from sklearn.cluster import KMeans, AgglomerativeClustering
from openai import OpenAI
from dotenv import load_dotenv

from app.vector_store import create_store, make_where

load_dotenv()

app = FastAPI(title="Idobata Embedding Service")

# このサービスを呼ぶのは idea-backend だけ（ブラウザからは呼ばない）ので、CORS は許可しない。
# /api/* には、idea-backend と共有する鍵（PYTHON_SERVICE_API_KEY）を x-service-key ヘッダーで求める。
SERVICE_KEY_HEADER = "x-service-key"

if not os.getenv("PYTHON_SERVICE_API_KEY"):
    print(
        "ERROR: PYTHON_SERVICE_API_KEY is not set. "
        "All /api/* requests will be rejected with 503 until it is set "
        "(set the same value for idea-backend and python-service)."
    )


@app.middleware("http")
async def require_service_key(request: Request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)

    expected = os.getenv("PYTHON_SERVICE_API_KEY", "")
    if not expected:
        print("ERROR: rejected /api/* request because PYTHON_SERVICE_API_KEY is not set")
        return JSONResponse(
            status_code=503,
            content={"detail": "PYTHON_SERVICE_API_KEY is not configured"},
        )

    provided = request.headers.get(SERVICE_KEY_HEADER, "")
    if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        return JSONResponse(status_code=401, content={"detail": "Invalid service key"})

    return await call_next(request)

# 送り先は OPENAI_BASE_URL（LiteLLM など）と OPENAI_API_KEY で決まる。OpenAI のクライアントが環境変数から読む
client = OpenAI()
# 埋め込みのモデル。OpenAI 互換の別の送り先（OPENAI_BASE_URL）では、その送り先でのモデル名
# （Azure OpenAI ならデプロイ名）にする
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")


# ベクトルの保存先（Chroma か DocumentDB）。VECTOR_STORE で選ぶ
store = create_store()
print(f"DEBUG: Vector store initialized: {type(store).__name__}")

class Item(BaseModel):
    id: str
    text: str
    topicId: str
    questionId: Optional[str] = None
    itemType: str  # "problem" or "solution"

class EmbeddingRequest(BaseModel):
    items: List[Item]

class EmbeddingResponse(BaseModel):
    status: str
    generatedCount: int
    errors: List[str] = []

class SearchFilter(BaseModel):
    topicId: str
    questionId: Optional[str] = None
    itemType: str  # "problem" or "solution"

class SearchRequest(BaseModel):
    queryVector: List[float]
    filter: SearchFilter
    k: int = 5

class SearchResult(BaseModel):
    id: str
    similarity: float

class SearchResponse(BaseModel):
    results: List[SearchResult]

class ClusteringFilter(BaseModel):
    topicId: str
    questionId: Optional[str] = None
    itemType: str  # "problem" or "solution"

class ClusteringRequest(BaseModel):
    filter: ClusteringFilter
    method: str  # "kmeans" or "hierarchical"
    params: Dict[str, Any]

class ClusterItem(BaseModel):
    id: str
    cluster: int

class ClusteringResponse(BaseModel):
    # Allow either a list of flat clusters or a nested tree structure
    clusters: Union[List[ClusterItem], Dict[str, Any]] = Field(
        ..., description="List of items with cluster assignments (kmeans) or a nested tree structure (hierarchical)"
    )

async def generate_embeddings(texts: List[str]) -> List[List[float]]:
    try:
        print(f"DEBUG: Generating embeddings for {len(texts)} texts")
        if texts:
            print(f"DEBUG: First text sample: {texts[0][:100]}...")
        
        # Process in batches of 100 to avoid API limits
        batch_size = 100
        all_embeddings = []
        
        for i in range(0, len(texts), batch_size):
            batch_texts = texts[i:i+batch_size]
            print(f"DEBUG: Processing batch {i//batch_size + 1} with {len(batch_texts)} texts")
            
            response = client.embeddings.create(
                input=batch_texts,
                model=EMBEDDING_MODEL,
                encoding_format="float" # Recommended for text-embedding-3
            )
            
            batch_embeddings = [embedding.embedding for embedding in response.data]
            all_embeddings.extend(batch_embeddings)
            print(f"DEBUG: Generated {len(batch_embeddings)} embeddings in this batch")
        
        print(f"DEBUG: Generated {len(all_embeddings)} embeddings in total")
        if all_embeddings:
            print(f"DEBUG: First embedding dimensions: {len(all_embeddings[0])}")
            print(f"DEBUG: First embedding sample: {all_embeddings[0][:5]}...")
        
        return all_embeddings
    except Exception as e:
        print(f"ERROR in generate_embeddings: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error generating embeddings: {str(e)}")

@app.get("/")
async def root():
    return {"message": "Idobata Embedding Service API"}

@app.post("/api/embeddings/generate", response_model=EmbeddingResponse)
async def create_embeddings(request: EmbeddingRequest):
    print(f"DEBUG: Received embedding request with {len(request.items)} items")
    
    if not request.items:
        print("DEBUG: No items to process")
        return EmbeddingResponse(status="success", generatedCount=0)
    
    texts = [item.text for item in request.items]
    ids = [item.id for item in request.items]
    
    print(f"DEBUG: Processing items with IDs: {ids}")
    print(f"DEBUG: First item ID: {ids[0]}, text sample: {texts[0][:100]}...")
    
    try:
        print("DEBUG: Calling generate_embeddings function")
        embeddings = await generate_embeddings(texts)
        print(f"DEBUG: Successfully generated {len(embeddings)} embeddings")
        
        metadatas = [
            {
                "topicId": item.topicId,
                "questionId": item.questionId if item.questionId else "",
                "itemType": item.itemType
            }
            for item in request.items
        ]
        
        print(f"DEBUG: Prepared metadata for {len(metadatas)} items")
        print(f"DEBUG: First item metadata: {metadatas[0]}")
        
        store.upsert(ids, embeddings, metadatas)
        print(f"DEBUG: Upserted {len(ids)} embeddings")
        
        return EmbeddingResponse(
            status="success",
            generatedCount=len(embeddings)
        )
    
    except Exception as e:
        print(f"ERROR in create_embeddings: {str(e)}")
        return EmbeddingResponse(
            status="error",
            generatedCount=0,
            errors=[str(e)]
        )

@app.post("/api/vectors/search", response_model=SearchResponse)
async def search_vectors(request: SearchRequest):
    print(f"DEBUG search_vectors: Received request for topicId={request.filter.topicId}, itemType={request.filter.itemType}, k={request.k}")
    
    try:
        found = store.search(request.queryVector, make_where(request.filter), request.k)
    except Exception as query_error:
        print(f"ERROR search_vectors: vector search failed: {str(query_error)}")
        raise HTTPException(status_code=500, detail=f"Vector search failed: {str(query_error)}")

    # 保存先が返すのは距離（小さいほど近い）。類似度は大きいほど近い値にする
    return SearchResponse(
        results=[SearchResult(id=item_id, similarity=1 - distance) for item_id, distance in found]
    )

# Helper function to build the tree structure from AgglomerativeClustering results
def build_tree(model, item_ids):
    n_samples = len(item_ids)
    children = model.children_
    n_nodes = children.shape[0] # Number of merge operations
    nodes = {}

    # Initialize leaf nodes
    for i in range(n_samples):
        nodes[i] = {"is_leaf": True, "item_id": item_ids[i], "count": 1}

    # Build internal nodes iteratively
    for i in range(n_nodes):
        node_id = n_samples + i # ID for the new internal node
        child1_id, child2_id = children[i] # IDs of the nodes being merged

        node1 = nodes[child1_id]
        node2 = nodes[child2_id]

        nodes[node_id] = {
            "is_leaf": False,
            "children": [node1, node2],
            "count": node1.get("count", 0) + node2.get("count", 0),
        }
        # Optional: Clean up child nodes from the dictionary if memory becomes an issue for very large trees
        # del nodes[child1_id]
        # del nodes[child2_id]

    # The root node is the last one created, handle case with only one cluster/node
    root_node_id = n_samples + n_nodes - 1 if n_nodes > 0 else 0
    return nodes.get(root_node_id)

@app.post("/api/vectors/cluster", response_model=ClusteringResponse)
async def cluster_vectors(request: ClusteringRequest):
    where_filter = make_where(request.filter)
    item_ids, embeddings_list = store.fetch(where_filter)

    if not item_ids:
        print(f"DEBUG cluster_vectors: No items found for filter: {where_filter}")
        return ClusteringResponse(clusters=[])

    # Explicitly check if the list is None or empty
    if embeddings_list is None or len(embeddings_list) == 0:
         print(f"DEBUG cluster_vectors: No embeddings found for items: {item_ids}")
         # Return null for clusters field consistent with API definition for empty/error cases
         return ClusteringResponse(clusters=None)
    embeddings_array = np.array(embeddings_list)

    if request.method == "kmeans":
        n_clusters_req = request.params.get("n_clusters", 5) # Default to 5 for kmeans
        n_clusters = 5 # Default value
        # Ensure n_clusters is an integer
        try:
            n_clusters = int(n_clusters_req)
            if n_clusters < 1:
                 print(f"WARNING: n_clusters must be at least 1 for k-means. Defaulting to 5.")
                 n_clusters = 5
        except (ValueError, TypeError):
            print(f"WARNING: Invalid n_clusters value for k-means: {n_clusters_req}. Defaulting to 5.")
            n_clusters = 5

        print(f"DEBUG cluster_vectors: Running K-Means with n_clusters={n_clusters}")
        try:
            # Use n_init='auto' or a specific number like 10 to avoid warnings
            model = KMeans(n_clusters=n_clusters, n_init='auto')
            labels = model.fit_predict(embeddings_array)
        except Exception as kmeans_error:
            print(f"ERROR cluster_vectors: KMeans failed: {str(kmeans_error)}")
            raise HTTPException(status_code=500, detail=f"KMeans clustering failed: {str(kmeans_error)}")

    elif request.method == "hierarchical":
        # Hierarchical clustering now takes no parameters from the request.
        # We will compute the full tree by setting distance_threshold=0.
        linkage = request.params.get("linkage", "ward") # Allow specifying linkage, default to 'ward'

        # --- Parameters for AgglomerativeClustering to compute the full tree ---
        model_params = {
            'linkage': linkage,
            'distance_threshold': 0, # Compute the full tree
            'n_clusters': None      # Must be None when distance_threshold is set
        }
        # 'ward' linkage requires euclidean metric (default).
        # If using a different linkage that works better with cosine distance (like 'average' or 'complete'),
        # you might consider adding 'metric': 'cosine'.
        # if linkage != 'ward':
        #     model_params['metric'] = 'cosine'

        print(f"DEBUG cluster_vectors: Using Hierarchical (full tree) with linkage={linkage}")

        try:
            print(f"DEBUG cluster_vectors: Initializing AgglomerativeClustering with params: {model_params}")
            model = AgglomerativeClustering(**model_params)
            model.fit(embeddings_array) # Fit the model to compute the linkage matrix
        except Exception as model_error:
             print(f"ERROR cluster_vectors: AgglomerativeClustering failed: {str(model_error)}")
             raise HTTPException(status_code=500, detail=f"Clustering model execution failed ({type(model_error).__name__}): {str(model_error)}")

        # Build the tree structure using the computed model attributes
        print(f"DEBUG cluster_vectors: Building tree structure...")
        tree_structure = build_tree(model, item_ids)

        if not tree_structure:
             print(f"ERROR cluster_vectors: Failed to build tree structure.")
             raise HTTPException(status_code=500, detail="Failed to build hierarchical tree structure")

        # Return the hierarchical structure
        return ClusteringResponse(clusters=tree_structure)

    else: # Should not be reached if method is validated earlier, but good practice
        raise HTTPException(status_code=400, detail=f"Unsupported clustering method: {request.method}")

    # This part is now only reached for kmeans
    clusters = []
    for i, label in enumerate(labels):
        item_id = item_ids[i] # Use item_ids fetched via get()
        clusters.append(
            ClusterItem(
                id=item_id,
                cluster=int(label) # Ensure label is int
            )
        )

    return ClusteringResponse(clusters=clusters)

class TransientEmbeddingRequest(BaseModel):
    text: str

class TransientEmbeddingResponse(BaseModel):
    embedding: List[float]

@app.post("/api/embeddings/transient", response_model=TransientEmbeddingResponse)
async def create_transient_embedding(request: TransientEmbeddingRequest):
    try:
        embeddings = await generate_embeddings([request.text])
        return TransientEmbeddingResponse(embedding=embeddings[0])
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating embedding: {str(e)}")
