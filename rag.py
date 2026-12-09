# %% [markdown]
# # RAG from scratch
#
# Retrieval-Augmented Generation in four small steps, with nothing hidden:
#
# 1. **Embed** the documents: turn each text into a vector of numbers.
# 2. **Retrieve** the documents whose vectors are closest to the question's vector.
# 3. **Augment** a prompt with what was retrieved.
# 4. **Generate** an answer with a local LLM that is told to use only that context.
#
# Everything lives in memory, so there is no database and no web server. The app in `src/`
# does the same four steps with PostgreSQL + pgvector, chunking, streaming and a UI.
#
# **Requirements:** [Ollama](https://ollama.com) running locally, with the two models below
# (`ollama pull embeddinggemma:latest` and `ollama pull gemma4:latest`).
# Run the cells one by one (VS Code, Jupyter) or the whole file: `uv run python rag.py`.

# %%
# numpy: vector maths. ollama: client for a local Ollama server (embeddings and chat).
import numpy as np
import ollama

# %% [markdown]
# ## 1. The knowledge base
#
# A RAG system answers from a collection of documents. Here it is a plain list of strings;
# in the real app it is whatever you upload.

# %%
documents = [
    "Machine learning is a field of artificial intelligence that lets computers learn "
    "patterns from data.",
    "Machine learning gives systems the ability to improve their performance without being "
    "explicitly programmed.",
    "Instead of just following fixed rules, machine learning discovers hidden relationships "
    "in data.",
    "The field combines statistics, algorithms and computing power to extract knowledge.",
    "The goal is to build models that generalize beyond the examples seen during training.",
    "Machine learning applications range from movie recommendations to medical diagnoses.",
    "Machine learning algorithms turn raw data into useful predictions.",
    "Unlike traditional software, ML adapts as new data arrives.",
    "Learning can be supervised, unsupervised or reinforcement-based, depending on the "
    "type of problem.",
    "In practice, machine learning is the engine behind many advances in computer vision "
    "and natural language processing.",
    "More than finding patterns, machine learning helps make decisions based on evidence.",
]

# %% [markdown]
# ## 2. Embeddings
#
# An **embedding** is a list of numbers that represents the *meaning* of a text. Texts with
# similar meanings get vectors that point in similar directions, which is what makes
# "search by meaning" possible.
#
# EmbeddingGemma was trained with a short task prefix on queries and on documents, and
# retrieval is better when you use them. Other embedding models may want none.

# %%
EMBED_MODEL = "embeddinggemma:latest"  # text -> vector
TEXT_MODEL = "gemma4:latest"  # writes the final answer
QUERY_PREFIX = "task: search result | query: "
DOCUMENT_PREFIX = "title: none | text: "

# One batched call embeds every document. The result is a matrix: one row per document.
response = ollama.embed(model=EMBED_MODEL, input=[DOCUMENT_PREFIX + doc for doc in documents])
doc_embeddings = np.array(response["embeddings"])

doc_embeddings.shape  # (number of documents, number of dimensions)

# %% [markdown]
# ## 3. Retrieval
#
# **Cosine similarity** compares the *direction* of two vectors and ignores their length:
#
# $$\cos(\theta) = \frac{a \cdot b}{\lVert a \rVert \, \lVert b \rVert}$$
#
# It ranges from -1 to 1; closer to 1 means more similar.


# %%
def cosine_similarity(a, b):
    """Cosine similarity of two vectors."""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))


# %%
def retrieve(query, top_k=3):
    """Return the `top_k` documents most similar to the question, with their scores."""
    # The question goes through the same embedding model as the documents.
    response = ollama.embed(model=EMBED_MODEL, input=QUERY_PREFIX + query)
    query_embedding = np.array(response["embeddings"][0])

    scores = [cosine_similarity(query_embedding, doc_emb) for doc_emb in doc_embeddings]
    best_first = np.argsort(scores)[::-1]  # indexes sorted from most to least similar
    return [(documents[i], float(scores[i])) for i in best_first[:top_k]]


# %% [markdown]
# ## 4. Generation
#
# The retrieved text goes into the prompt, and the instructions tell the model to rely on
# it alone. That is what keeps the answer grounded and cuts down on invented facts.
# The context is wrapped in tags so the model can tell it apart from the question.


# %%
def generate_answer(query, retrieved_docs):
    """Ask the LLM to answer `query` using only the retrieved documents."""
    context = "\n".join(doc for doc, _score in retrieved_docs)

    response = ollama.chat(
        model=TEXT_MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a machine learning expert. Answer using only the context "
                    "provided. If the context is not enough, say so."
                ),
            },
            {
                "role": "user",
                "content": f"<context>\n{context}\n</context>\n\nQuestion: {query}",
            },
        ],
    )
    return response.message.content


# %% [markdown]
# ## Putting it together


# %%
def rag(query, top_k=3):
    """The whole pipeline: retrieve, then generate. Returns the answer and its sources."""
    retrieved = retrieve(query, top_k)
    answer = generate_answer(query, retrieved)
    return answer, retrieved


# %%
answer, sources = rag("What is machine learning?")
print(answer)

# %% [markdown]
# Always look at the sources: they show *why* the model said what it said, and they are the
# first place to look when an answer is wrong.

# %%
for doc, similarity in sources:
    print(f" - {similarity:.3f}: {doc}")

# %% [markdown]
# ## Try it
#
# - Ask something the documents do not cover. Does the model admit it does not know?
# - Change `top_k`. When does extra context start to hurt?
# - Remove the prefixes and compare the scores.
# - Then open the app in `src/` and see what changes when there are thousands of chunks
#   instead of eleven sentences.
