import pytest
from backend.rag.store import PgVectorStore
from backend.schemas import AccessScope
from scripts.eval_wiki_rag import CharacterVectors


def test_scoped_search_and_version_replacement(sessions):
    def store(kb, user):
        return PgVectorStore(
            sessions, CharacterVectors(), kb, scope=AccessScope(user_id=user)
        )

    def write(target, doc, word):
        target.replace_document(
            doc, doc, [dict(chunk_id=doc, chunk_index=0, content=word)]
        )

    owner = store("ka", "a")
    stranger = store("ka", "b")
    write(owner, "one", "initial")
    for search in (stranger.keyword_search, stranger.vector_search):
        assert not search("initial")
    with pytest.raises(PermissionError):
        write(stranger, "one", "changed")
    with pytest.raises(PermissionError):
        stranger.delete_document("one")
    first = owner.keyword_search("initial")[0]
    write(owner, "one", "updated")
    assert not owner.keyword_search("initial")
    assert [r.content for r in owner.vector_search("initial")] == ["updated"]
    assert (
        owner.vector_search("updated")[0].metadata["source_version_id"]
        != first.metadata["source_version_id"]
    )
    with pytest.raises(PermissionError):
        write(store("pub", "a"), "two", "public")
    write(store("pub", "editor"), "two", "public")
    assert store("pub", "b").keyword_search("public")[0].content == "public"
