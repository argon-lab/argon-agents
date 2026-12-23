"""Checkpoint collection preparation, without an Argon stack."""

from unittest.mock import Mock, patch

import pytest
from pymongo.errors import OperationFailure

pytest.importorskip("langgraph.checkpoint.mongodb")

from argon_agents.langgraph import ArgonCheckpointSaver


@pytest.mark.parametrize("exists", [False, True])
def test_prepared_collections_do_not_require_collmod(exists):
    db = Mock()
    # A readWrite user can create the collection and read its options, but
    # not run collMod. Model the server's options after successful creation.
    db.list_collection_names.return_value = ["a", "b"] if exists else []
    db.__getitem__ = Mock(return_value=Mock())
    db["a"].options.return_value = {"changeStreamPreAndPostImages": {"enabled": True}}
    db.command.side_effect = OperationFailure("not authorized", code=13)
    client = Mock()
    client.get_default_database.return_value.name = "sandbox"
    client.__getitem__ = Mock(return_value=db)
    with patch("argon_agents.langgraph.MongoClient", return_value=client), patch(
        "argon_agents.langgraph.MongoDBSaver.__init__", return_value=None
    ):
        ArgonCheckpointSaver("mongodb://localhost/sandbox",
                             checkpoint_collection_name="a", writes_collection_name="b")
    db.command.assert_not_called()
    assert db.create_collection.call_count == (0 if exists else 2)


def test_unprepared_collection_requires_successful_collmod():
    db = Mock()
    db.list_collection_names.return_value = ["checkpoints", "checkpoint_writes"]
    db.__getitem__ = Mock(return_value=Mock())
    db["checkpoints"].options.return_value = {}
    db.command.side_effect = OperationFailure("not authorized", code=13)
    client = Mock()
    client.get_default_database.return_value.name = "sandbox"
    client.__getitem__ = Mock(return_value=db)
    with patch("argon_agents.langgraph.MongoClient", return_value=client), patch(
        "argon_agents.langgraph.MongoDBSaver.__init__", return_value=None
    ) as initialize:
        with pytest.raises(OperationFailure, match="not authorized"):
            ArgonCheckpointSaver("mongodb://localhost/sandbox")
    initialize.assert_not_called()


def test_failed_saver_setup_discards_new_sandbox():
    argon = Mock()
    sandbox = argon.create_sandbox.return_value
    sandbox.connection_string = "mongodb://localhost/sandbox"
    sandbox.discard.side_effect = RuntimeError("discard unavailable")
    with patch.object(ArgonCheckpointSaver, "__init__", side_effect=OperationFailure("not authorized", code=13)):
        with pytest.raises(OperationFailure, match="not authorized"):
            ArgonCheckpointSaver.from_sandbox(argon, "project", credential=True)
    sandbox.discard.assert_called_once_with()
    assert argon.create_sandbox.call_args.kwargs["credential"] is True
