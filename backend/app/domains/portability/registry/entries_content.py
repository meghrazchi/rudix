"""Portability registry entries: tenant data, content (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    Policy,
    TableEntry,
    child,
    drop,
    json_refs,
    object_ref,
    reissue,
    target_org,
    tenant,
)

_RELATIONS = "derived from the documents, computed again after the import"
_SOURCE_ACCESS = "who can see an item in its source; read again by the first sync"

CONTENT: tuple[TableEntry, ...] = (
    tenant("activity_timeline_events"),
    tenant(
        "answer_shares",
        users=("shared_by_user_id",),
        rules={
            "token": reissue("share link token"),
            "password_hash": drop("share password"),
            "allowed_user_ids": json_refs(("$[*]", "users")),
        },
    ),
    child("chat_messages", (("chat_session_id", "chat_sessions"),)),
    tenant("chat_sessions", users=("user_id",)),
    tenant(
        "chat_shares",
        users=("shared_by_user_id",),
        rules={
            "token": reissue("share link token"),
        },
    ),
    child(
        "citations",
        (("chat_message_id", "chat_messages"), ("chat_session_id", "chat_sessions")),
    ),
    child(
        "collection_access_grants",
        (("collection_id", "collections"),),
        users=("granted_by_id",),
    ),
    child("collection_documents", (("collection_id", "collections"),)),
    tenant("collections", users=("owner_id", "review_owner_id")),
    child(
        "document_chunks",
        (("document_id", "documents"),),
        rules={
            "organization_id": target_org(),
            "text_search_vector": drop("derived full-text vector, rebuilt on import"),
            "fts_vector": drop("derived full-text vector, rebuilt on import"),
            "qdrant_point_id": drop("environment-specific point id, set when vectors load"),
        },
        note="organization_id is nullable, so the document is the tenant anchor",
    ),
    tenant("document_link_keys", policy=Policy.SKIP, note=_RELATIONS),
    tenant("document_metadata"),
    child("document_pages", (("document_id", "documents"),)),
    tenant("document_processing_stages"),
    tenant("document_references", users=("reviewer_id",)),
    tenant("document_relations", policy=Policy.SKIP, note=_RELATIONS),
    tenant("document_stage_artifacts"),
    tenant("document_versions", users=("created_by_user_id",)),
    tenant(
        "documents",
        users=("review_owner_id", "trusted_by_id", "uploaded_by_user_id"),
        rules={
            "storage_object_key": object_ref(),
            "storage_bucket": object_ref(),
        },
    ),
    tenant("external_group_members", policy=Policy.SKIP, note=_SOURCE_ACCESS),
    tenant("external_item_access", policy=Policy.SKIP, note=_SOURCE_ACCESS),
    tenant("external_item_readers", policy=Policy.SKIP, note=_SOURCE_ACCESS),
    tenant("external_item_tombstones"),
    tenant("external_items"),
    tenant("external_principals", policy=Policy.SKIP, note=_SOURCE_ACCESS),
    tenant(
        "external_sources",
        rules={
            "config": drop("provider settings may reference environment-specific auth"),
            "sync_cursor": drop("provider cursor, the first sync is a full sync"),
        },
    ),
    tenant("feedback_review_items", users=("reviewer_id",)),
    tenant("message_feedback", users=("user_id",)),
    tenant("metadata_audit_log", users=("changed_by_id",)),
    tenant("metadata_fields"),
    tenant("notifications", users=("user_id",)),
    tenant("org_embedding_generation_documents"),
    tenant("org_embedding_generations", users=("requested_by_id",)),
    tenant("organization_chunking_profiles", users=("created_by_user_id", "updated_by_user_id")),
    tenant(
        "organizations",
        rules={
            "lifecycle_state": drop(
                "operational state; the importer sets importing, then active, itself"
            ),
        },
    ),
    child("pipeline_events", (("pipeline_run_id", "pipeline_runs"),)),
    tenant("pipeline_runs"),
    tenant("query_knowledge_gaps"),
    tenant("source_acl_mappings", users=("user_id",)),
    tenant("source_documents", users=("review_owner_id",)),
    tenant("source_references"),
    tenant("user_memory_preferences", users=("user_id",)),
    tenant("user_notification_preferences", users=("user_id",)),
    child("verified_answer_citations", (("verified_answer_id", "verified_answers"),)),
    child(
        "verified_answer_versions",
        (("verified_answer_id", "verified_answers"),),
        users=("changed_by_id",),
    ),
    tenant("verified_answers", users=("approved_by_id", "created_by_id", "owner_id")),
)
