"""SeekDB 向量库封装：collection 懒加载 + 线程锁。"""
import threading
from pathlib import Path

import pyseekdb
from pyseekdb import HNSWConfiguration

from config import Config

_store = None
_store_lock = threading.Lock()


class VectorStore:
    def __init__(self):
        Config.SEEKDB_PATH.parent.mkdir(parents=True, exist_ok=True)
        admin = pyseekdb.AdminClient(path=str(Config.SEEKDB_PATH))
        names = {db.name for db in admin.list_databases()}
        if Config.SEEKDB_DATABASE not in names:
            admin.create_database(Config.SEEKDB_DATABASE)

        self.client = pyseekdb.Client(
            path=str(Config.SEEKDB_PATH),
            database=Config.SEEKDB_DATABASE,
        )
        self.collection = self.client.get_or_create_collection(
            name=Config.SEEKDB_COLLECTION,
            configuration=HNSWConfiguration(
                dimension=Config.VECTOR_DIM,
                distance="l2",
            ),
            embedding_function=None,
        )
        self.lock = threading.RLock()

    def count(self) -> int:
        with self.lock:
            return self.collection.count()

    def add_chunks(self, ids, documents, metadatas, embeddings, batch_size: int = 100):
        with self.lock:
            total = len(ids)
            for start in range(0, total, batch_size):
                end = min(start + batch_size, total)
                self.collection.add(
                    ids=ids[start:end],
                    documents=documents[start:end],
                    metadatas=metadatas[start:end],
                    embeddings=embeddings[start:end],
                )
            self.collection.refresh_index()

    def update_metadatas(self, ids, metadatas, batch_size: int = 100):
        if not ids:
            return
        with self.lock:
            for start in range(0, len(ids), batch_size):
                end = min(start + batch_size, len(ids))
                self.collection.update(
                    ids=ids[start:end],
                    metadatas=metadatas[start:end],
                )

    def delete_ids(self, ids):
        if not ids:
            return
        with self.lock:
            self.collection.delete(ids=list(ids))

    def query(self, query_embedding, n_results: int, material_ids):
        with self.lock:
            return self.collection.query(
                query_embeddings=query_embedding,
                n_results=n_results,
                where={"material_id": {"$in": list(material_ids)}},
                include=["documents", "metadatas", "distances"],
            )


def get_store() -> VectorStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = VectorStore()
    return _store
