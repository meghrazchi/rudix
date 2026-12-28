"""Sanitized settings snapshot (no secrets) for diagnostics endpoints."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.config import Settings


def sanitized_snapshot(settings: Settings) -> dict[str, Any]:
    return {
        "environment": settings.environment.value,
        "log_level": settings.log_level,
        "log_format": settings.log_format.value,
        "api_name": settings.api_name,
        "api_version": settings.api_version,
        "api_prefix": settings.api_prefix,
        "api_base_url": str(settings.api_base_url),
        "frontend_base_url": str(settings.frontend_base_url),
        "cors_origins": [str(origin) for origin in settings.cors_origins],
        "database_url": settings._sanitize_url(str(settings.database_url)),
        "database_echo": settings.database_echo,
        "qdrant_url": str(settings.qdrant_url),
        "qdrant_collection": settings.qdrant_collection,
        "qdrant_vector_size": settings.qdrant_vector_size,
        "qdrant_distance": settings.qdrant_distance.value,
        "qdrant_timeout_seconds": settings.qdrant_timeout_seconds,
        "qdrant_bootstrap_collection": settings.qdrant_bootstrap_collection,
        "qdrant_api_key_set": settings.qdrant_api_key is not None,
        "object_storage_endpoint": str(settings.object_storage_endpoint),
        "object_storage_access_key_set": bool(settings.object_storage_access_key),
        "object_storage_bucket": settings.object_storage_bucket,
        "object_storage_bootstrap_bucket": settings.object_storage_bootstrap_bucket,
        "object_storage_secret_key_set": bool(
            settings._secret_value(settings.object_storage_secret_key)
        ),
        "rabbitmq_url": settings._sanitize_url(str(settings.rabbitmq_url)),
        "rabbitmq_connect_timeout_seconds": settings.rabbitmq_connect_timeout_seconds,
        "celery_result_backend_enabled": settings.celery_result_backend_enabled,
        "celery_task_default_queue": settings.celery_task_default_queue,
        "celery_queue_documents_processing": settings.celery_queue_documents_processing,
        "celery_queue_documents_deletion": settings.celery_queue_documents_deletion,
        "celery_queue_documents_reindex": settings.celery_queue_documents_reindex,
        "celery_queue_evaluations": settings.celery_queue_evaluations,
        "celery_queue_connector_sync": settings.celery_queue_connector_sync,
        "connector_sync_schedule_poll_interval_seconds": settings.connector_sync_schedule_poll_interval_seconds,
        "celery_task_max_retries": settings.celery_task_max_retries,
        "celery_retry_backoff_seconds": settings.celery_retry_backoff_seconds,
        "celery_retry_backoff_max_seconds": settings.celery_retry_backoff_max_seconds,
        "celery_retry_jitter": settings.celery_retry_jitter,
        "document_processing_stale_seconds": settings.document_processing_stale_seconds,
        "document_reaper_interval_seconds": settings.document_reaper_interval_seconds,
        "document_reaper_max_attempts": settings.document_reaper_max_attempts,
        "document_reaper_batch_size": settings.document_reaper_batch_size,
        "celery_worker_prefetch_multiplier": settings.celery_worker_prefetch_multiplier,
        "redis_url": settings._sanitize_url(str(settings.redis_url)),
        "redis_socket_connect_timeout_seconds": settings.redis_socket_connect_timeout_seconds,
        "redis_socket_timeout_seconds": settings.redis_socket_timeout_seconds,
        "cache_enabled": settings.cache_enabled,
        "cache_ttl_flags_seconds": settings.cache_ttl_flags_seconds,
        "cache_ttl_policies_seconds": settings.cache_ttl_policies_seconds,
        "cache_ttl_profiles_seconds": settings.cache_ttl_profiles_seconds,
        "cache_ttl_permissions_seconds": settings.cache_ttl_permissions_seconds,
        "cache_ttl_auth_session_seconds": settings.cache_ttl_auth_session_seconds,
        "cache_operation_timeout_ms": settings.cache_operation_timeout_ms,
        "rate_limit_enabled": settings.rate_limit_enabled,
        "rate_limit_disable_in_development": settings.rate_limit_disable_in_development,
        "rate_limit_disable_in_test": settings.rate_limit_disable_in_test,
        "rate_limit_redis_failure_mode": settings.rate_limit_redis_failure_mode.value,
        "rate_limit_window_seconds": settings.rate_limit_window_seconds,
        "rate_limit_upload_requests": settings.rate_limit_upload_requests,
        "rate_limit_chat_requests": settings.rate_limit_chat_requests,
        "rate_limit_evaluation_requests": settings.rate_limit_evaluation_requests,
        "rate_limit_delete_requests": settings.rate_limit_delete_requests,
        "rate_limit_admin_requests": settings.rate_limit_admin_requests,
        "rate_limit_connector_requests": settings.rate_limit_connector_requests,
        "rate_limit_contact_requests": settings.rate_limit_contact_requests,
        "rate_limit_bot_requests": settings.rate_limit_bot_requests,
        "rate_limit_auth_login_requests": settings.rate_limit_auth_login_requests,
        "rate_limit_auth_refresh_requests": settings.rate_limit_auth_refresh_requests,
        "rate_limit_auth_logout_requests": settings.rate_limit_auth_logout_requests,
        "rate_limit_auth_password_requests": settings.rate_limit_auth_password_requests,
        "rate_limit_org_enabled": settings.rate_limit_org_enabled,
        "rate_limit_org_limit_multiplier": settings.rate_limit_org_limit_multiplier,
        "usage_touch_flush_interval_seconds": settings.usage_touch_flush_interval_seconds,
        "usage_touch_flush_batch_size": settings.usage_touch_flush_batch_size,
        "evaluation_prevent_duplicate_active_runs": settings.evaluation_prevent_duplicate_active_runs,
        "dependency_connect_timeout_seconds": settings.dependency_connect_timeout_seconds,
        "dependency_read_timeout_seconds": settings.dependency_read_timeout_seconds,
        "dependency_max_retries": settings.dependency_max_retries,
        "openai_api_key_set": settings.openai_api_key is not None,
        "openai_embedding_model": settings.openai_embedding_model,
        "openai_llm_model": settings.openai_llm_model,
        "local_embedding_base_url_set": settings.local_embedding_base_url is not None,
        "local_embedding_api_key_set": settings.local_embedding_api_key is not None,
        "local_embedding_model": settings.local_embedding_model,
        "local_embedding_timeout_seconds": settings.local_embedding_timeout_seconds,
        "llm_retry_max_attempts": settings.llm_retry_max_attempts,
        "llm_retry_base_seconds": settings.llm_retry_base_seconds,
        "llm_retry_max_seconds": settings.llm_retry_max_seconds,
        "openai_llm_input_cost_per_million_tokens_usd": settings.openai_llm_input_cost_per_million_tokens_usd,
        "openai_llm_output_cost_per_million_tokens_usd": settings.openai_llm_output_cost_per_million_tokens_usd,
        "auth_provider": settings.auth_provider.value,
        "app_auth_secret_set": bool(settings._secret_value(settings.app_auth_secret)),
        "app_auth_access_token_ttl_seconds": settings.app_auth_access_token_ttl_seconds,
        "app_auth_refresh_token_ttl_seconds": settings.app_auth_refresh_token_ttl_seconds,
        "app_auth_issuer": settings.app_auth_issuer,
        "app_auth_audience": settings.app_auth_audience,
        "app_auth_clock_skew_seconds": settings.app_auth_clock_skew_seconds,
        "app_auth_cookie_domain": settings.app_auth_cookie_domain,
        "app_auth_cookie_secure": settings.app_auth_cookie_secure,
        "app_auth_cookie_same_site": settings.app_auth_cookie_same_site,
        "app_auth_cookie_path": settings.app_auth_cookie_path,
        "app_auth_login_password_set": bool(
            settings.app_auth_login_password
            and settings._secret_value(settings.app_auth_login_password)
        ),
        "app_auth_auto_provision_users": settings.app_auth_auto_provision_users,
        "app_auth_password_hash_memory_cost_kib": settings.app_auth_password_hash_memory_cost_kib,
        "app_auth_password_hash_time_cost": settings.app_auth_password_hash_time_cost,
        "app_auth_password_hash_parallelism": settings.app_auth_password_hash_parallelism,
        "app_auth_password_hash_length": settings.app_auth_password_hash_length,
        "app_auth_password_salt_length": settings.app_auth_password_salt_length,
        "auth_jwks_cache_ttl_seconds": settings.auth_jwks_cache_ttl_seconds,
        "clerk_jwks_url": str(settings.clerk_jwks_url) if settings.clerk_jwks_url else None,
        "clerk_jwt_issuer": str(settings.clerk_jwt_issuer) if settings.clerk_jwt_issuer else None,
        "clerk_jwt_audience": settings.clerk_jwt_audience,
        "supabase_jwks_url": str(settings.supabase_jwks_url)
        if settings.supabase_jwks_url
        else None,
        "supabase_jwt_issuer": str(settings.supabase_jwt_issuer)
        if settings.supabase_jwt_issuer
        else None,
        "supabase_jwt_audience": settings.supabase_jwt_audience,
        "sentry_dsn_set": settings.sentry_dsn is not None,
        "sentry_release": settings.sentry_release,
        "sentry_error_sample_rate": settings.sentry_error_sample_rate,
        "sentry_traces_sample_rate": settings.sentry_traces_sample_rate,
        "sentry_profiles_sample_rate": settings.sentry_profiles_sample_rate,
        "sentry_test_event_enabled": settings.is_sentry_test_event_enabled,
        "email": {
            "enabled": settings.email_enabled,
            "provider": settings.email_provider,
            "from_address": settings.email_from_address,
            "from_name": settings.email_from_name,
            "smtp_host": settings.smtp_host,
            "smtp_port": settings.smtp_port,
            "smtp_use_tls": settings.smtp_use_tls,
            "contact_receiver_email_set": settings.contact_receiver_email is not None,
            "resend_api_key_set": settings.resend_api_key is not None,
            "postmark_server_token_set": settings.postmark_server_token is not None,
        },
        "langfuse_enabled": settings.langfuse_enabled,
        "langfuse_base_url_set": settings.langfuse_base_url is not None,
        "langfuse_public_key_set": settings.langfuse_public_key is not None,
        "langfuse_secret_key_set": settings.langfuse_secret_key is not None,
        "langfuse_sample_rate": settings.langfuse_sample_rate,
        "langfuse_capture_input_output": settings.langfuse_capture_input_output,
        "langfuse_redaction_mode": settings.langfuse_redaction_mode.value,
        "metrics": {
            "enabled": settings.metrics_enabled,
            "path": settings.metrics_path,
            "require_auth": settings.metrics_require_auth,
            "bearer_token_set": settings.metrics_bearer_token is not None,
            "worker_metrics_enabled": settings.worker_metrics_enabled,
            "worker_metrics_port": settings.worker_metrics_port,
        },
        "max_upload_size_mb": settings.max_upload_size_mb,
        "malware_scan": {
            "enabled": settings.malware_scan_enabled,
            "required": settings.malware_scan_required,
            "bypass_on_unavailable": settings.malware_scan_bypass_on_unavailable,
            "clamav_host": settings.malware_scan_clamav_host,
            "clamav_port": settings.malware_scan_clamav_port,
            "timeout_seconds": settings.malware_scan_timeout_seconds,
            "max_bytes": settings.malware_scan_max_bytes,
            "stream_chunk_size_bytes": settings.malware_scan_stream_chunk_size_bytes,
        },
        "duplicate_detection": {
            "enabled": settings.duplicate_detection_enabled,
            "action": settings.duplicate_detection_action,
        },
        "dlp": {
            "enabled": settings.dlp_enabled,
            "action": settings.dlp_action,
            "min_findings": settings.dlp_min_findings,
        },
        "retrieval_initial_top_k": settings.retrieval_initial_top_k,
        "retrieval_final_top_k": settings.retrieval_final_top_k,
        "rerank_default_provider": settings.rerank_default_provider,
        "rerank_default_model_name": settings.rerank_default_model_name,
        "rerank_default_timeout_seconds": settings.rerank_default_timeout_seconds,
        "rerank_default_batch_size": settings.rerank_default_batch_size,
        "rerank_default_input_candidates": settings.rerank_default_input_candidates,
        "rerank_default_candidate_chars": settings.rerank_default_candidate_chars,
        "rerank_default_fallback_behavior": settings.rerank_default_fallback_behavior.value,
        "rerank_input_cost_per_million_tokens_usd": settings.rerank_input_cost_per_million_tokens_usd,
        "rerank_output_cost_per_million_tokens_usd": settings.rerank_output_cost_per_million_tokens_usd,
        "rerank_mmr_lambda": settings.rerank_mmr_lambda,
        "rerank_mmr_candidate_count": settings.rerank_mmr_candidate_count,
        "rerank_mmr_duplicate_similarity_threshold": settings.rerank_mmr_duplicate_similarity_threshold,
        "confidence_weight_top_similarity": settings.confidence_weight_top_similarity,
        "confidence_weight_average_similarity": settings.confidence_weight_average_similarity,
        "confidence_weight_rerank_score": settings.confidence_weight_rerank_score,
        "confidence_weight_citation_support": settings.confidence_weight_citation_support,
        "confidence_weight_agreement": settings.confidence_weight_agreement,
        "confidence_medium_threshold": settings.confidence_medium_threshold,
        "confidence_high_threshold": settings.confidence_high_threshold,
        "confidence_not_found_threshold": settings.confidence_not_found_threshold,
        "confidence_not_found_penalty_multiplier": settings.confidence_not_found_penalty_multiplier,
        "confidence_citation_coverage_target": settings.confidence_citation_coverage_target,
        "chunk_size_tokens": settings.chunk_size_tokens,
        "chunk_overlap_tokens": settings.chunk_overlap_tokens,
        "document_index_version": settings.document_index_version,
        "document_active_index_versions": list(settings.active_index_versions),
        "embedding_batch_max_items": settings.embedding_batch_max_items,
        "embedding_batch_max_tokens": settings.embedding_batch_max_tokens,
        "embedding_retry_max_attempts": settings.embedding_retry_max_attempts,
        "embedding_retry_base_seconds": settings.embedding_retry_base_seconds,
        "embedding_retry_max_seconds": settings.embedding_retry_max_seconds,
        "openai_embedding_cost_per_million_tokens_usd": settings.openai_embedding_cost_per_million_tokens_usd,
        "request_timeout_seconds": settings.request_timeout_seconds,
        "connector_credentials": {
            "encryption_key_set": settings.connector_credential_encryption_key is not None,
            "encryption_key_id": settings.connector_credential_encryption_key_id,
            "oauth_state_ttl_seconds": settings.connector_oauth_state_ttl_seconds,
            "rollout_stage": settings.connector_rollout_stage.value,
            "oauth_clients": [
                {
                    "provider_key": client.provider_key,
                    "client_id_set": bool(client.client_id),
                    "client_secret_set": bool(client.client_secret.get_secret_value()),
                    "redirect_uri": str(client.redirect_uri)
                    if client.redirect_uri is not None
                    else None,
                }
                for client in settings.connector_oauth_clients
            ],
        },
        "features": {
            "embeddings": settings.feature_enable_embeddings,
            "llm": settings.feature_enable_llm,
            "evaluations": settings.feature_enable_evaluations,
            "pipeline_explorer": settings.feature_enable_pipeline_explorer,
            "agents": settings.feature_enable_agents,
            "chunking_profiles": settings.feature_enable_chunking_profiles,
            "adaptive_chunking": settings.feature_enable_adaptive_chunking,
            "hybrid_retrieval": settings.feature_enable_hybrid_retrieval,
            "query_rewriting": settings.feature_enable_query_rewriting,
            "query_rewrite_preview": settings.feature_enable_query_rewrite_preview,
            "retrieval_parallel_max_calls": settings.retrieval_parallel_max_calls,
            "retrieval_parallel_timeout_ms": settings.retrieval_parallel_timeout_ms,
            "retrieval_parallel_max_retry_attempts": settings.retrieval_parallel_max_retry_attempts,
            "retrieval_parallel_max_total_tokens": settings.retrieval_parallel_max_total_tokens,
            "retrieval_parallel_max_total_cost_usd": settings.retrieval_parallel_max_total_cost_usd,
            "conflict_detection": settings.feature_enable_conflict_detection,
            "grounded_answer_verification": settings.feature_enable_grounded_answer_verification,
            "graph_rag": settings.feature_enable_graph_rag,
            "entity_extraction": settings.feature_enable_entity_extraction,
            "entity_resolution": settings.feature_enable_entity_resolution,
            "mcp": settings.feature_enable_mcp,
            "external_mcp_connectors": settings.feature_enable_external_mcp_connectors,
            "connectors": settings.feature_enable_connectors,
            "collaboration_bots": settings.feature_enable_collaboration_bots,
            "expose_config_snapshot": settings.feature_expose_config_snapshot,
            "language_aware_rag": settings.feature_enable_language_aware_rag,
            "advanced_pdf_extraction": settings.feature_enable_advanced_pdf_extraction,
            "pdf_extraction_tables": settings.pdf_extraction_enable_tables,
            "pdf_extraction_images": settings.pdf_extraction_enable_images,
            "ocr_quality_downranking": settings.feature_enable_ocr_quality_downranking,
        },
        "enterprise_graph": {
            "enabled": settings.enterprise_graph_enabled,
            "uri_set": settings.neo4j_uri is not None,
            "database": settings.neo4j_database,
            "connection_timeout_seconds": settings.neo4j_connection_timeout_seconds,
            "query_timeout_seconds": settings.neo4j_query_timeout_seconds,
            "max_connection_pool_size": settings.neo4j_max_connection_pool_size,
            "entity_resolution_enabled": settings.feature_enable_entity_resolution,
            "entity_resolution_auto_merge_threshold": settings.entity_resolution_auto_merge_threshold,
            "entity_resolution_review_threshold": settings.entity_resolution_review_threshold,
            "graph_rag_max_hops": settings.graph_rag_max_hops,
            "graph_rag_max_related_entities": settings.graph_rag_max_related_entities,
            "graph_rag_max_chunks": settings.graph_rag_max_chunks,
            "graph_rag_confidence_threshold": settings.graph_rag_confidence_threshold,
            "graph_rag_relation_type_allowlist": settings.graph_rag_relation_type_allowlist,
        },
        "answer_language_workspace_default": settings.answer_language_workspace_default,
        "collaboration_bots": {
            "slack_signing_secret_set": settings.bot_slack_signing_secret is not None,
            "slack_client_id_set": settings.bot_slack_client_id is not None,
            "slack_client_secret_set": settings.bot_slack_client_secret is not None,
            "slack_oauth_redirect_uri_set": settings.bot_slack_oauth_redirect_uri is not None,
            "teams_shared_secret_set": settings.bot_teams_shared_secret is not None,
            "process_events_async": settings.bot_process_events_async,
            "delivery_timeout_seconds": settings.bot_delivery_timeout_seconds,
        },
        "mcp": {
            "server_name": settings.mcp_server_name,
            "transport": settings.mcp_transport.value,
            "http_host": settings.mcp_http_host,
            "http_port": settings.mcp_http_port,
            "http_path": settings.mcp_http_path,
            "require_bearer_auth": settings.mcp_require_bearer_auth,
            "dev_principal_user_id_set": settings.mcp_dev_principal_user_id is not None,
            "dev_principal_organization_id_set": settings.mcp_dev_principal_organization_id
            is not None,
            "dev_principal_roles": settings.mcp_dev_principal_roles,
            "capabilities_owner": settings.mcp_capabilities_owner,
            "capabilities_admin": settings.mcp_capabilities_admin,
            "capabilities_member": settings.mcp_capabilities_member,
            "capabilities_viewer": settings.mcp_capabilities_viewer,
            "rate_limit_enabled": settings.mcp_rate_limit_enabled,
            "rate_limit_window_seconds": settings.mcp_rate_limit_window_seconds,
            "rate_limit_requests": settings.mcp_rate_limit_requests,
            "external_connectors_enabled": settings.feature_enable_external_mcp_connectors,
            "connector_rollout_stage": settings.connector_rollout_stage.value,
            "external_servers": [
                {
                    "server_id": server.server_id,
                    "enabled": server.enabled,
                    "transport": server.transport.value,
                    "base_url": str(server.base_url),
                    "auth_type": server.auth_type.value,
                    "auth_token_set": server.auth_token is not None,
                    "auth_header_name": server.auth_header_name,
                    "auth_header_value_set": server.auth_header_value is not None,
                    "allow_tools_count": len(server.allow_tools),
                    "allow_resources_count": len(server.allow_resources),
                    "required_roles": server.required_roles,
                    "capability_prefix": server.capability_prefix,
                    "expose_on_mcp_surface": server.expose_on_mcp_surface,
                }
                for server in settings.mcp_external_servers
            ],
        },
        # Production infrastructure (0.8.0): booleans (``*_set``) and sanitized values only,
        # never URLs with credentials. Each task adds its keys after its anchor.
        "infrastructure": {
            # anchor: v080-A2
            "backup_bucket": settings.backup_bucket,
            "backup_prefix": settings.backup_prefix,
            "backup_s3_endpoint_set": settings.backup_s3_endpoint is not None,
            "backup_s3_credentials_set": settings.backup_s3_access_key is not None
            and settings.backup_s3_secret_key is not None,
            "backup_s3_kms_key_id_set": settings.backup_s3_kms_key_id is not None,
            "backup_encryption_key_file_set": settings.backup_encryption_key_file is not None,
            # anchor: v080-B1
            "redis_cache_url_set": settings.redis_cache_url is not None,
            "celery_result_backend_url_set": settings.celery_result_backend_url is not None,
            "ws_chat_connection_limit_backend": settings.ws_chat_connection_limit_backend,
            "api_shutdown_drain_seconds": settings.api_shutdown_drain_seconds,
            # anchor: v080-B2
            "worker_metrics_multiprocess": settings.worker_metrics_multiprocess,
            "beat_heartbeat_interval_seconds": settings.beat_heartbeat_interval_seconds,
            # anchor: v080-B3
            "tracing_enabled": settings.tracing_enabled,
            "tracing_sample_ratio": settings.tracing_sample_ratio,
            "otel_exporter_otlp_endpoint_set": settings.otel_exporter_otlp_endpoint is not None,
            # anchor: v080-C2
            "database_replica_url_set": settings.database_replica_url is not None,
            "db_replica_max_lag_seconds": settings.db_replica_max_lag_seconds,
            # anchor: v080-D1
            "app_auth_secret_previous_set": settings.app_auth_secret_previous is not None,
        },
        # Product completeness (0.9.0): booleans (``*_set``) and sanitized values only, never
        # secrets, keys, or URLs with credentials. Each task adds its keys after its anchor.
        "product_completeness": {
            "billing_provider": settings.billing_provider,
            "auth_one_time_token_retention_hours": settings.auth_one_time_token_retention_hours,
            # anchor: v090-A1
            "auth_email_verification_required": settings.auth_email_verification_required,
            "auth_email_verification_enforced_from_set": (
                settings.auth_email_verification_enforced_from is not None
            ),
            "auth_email_verification_token_ttl_seconds": (
                settings.auth_email_verification_token_ttl_seconds
            ),
            "auth_password_reset_token_ttl_seconds": settings.auth_password_reset_token_ttl_seconds,
            "auth_password_min_length": settings.auth_password_min_length,
            "auth_password_max_length": settings.auth_password_max_length,
            "auth_password_required_character_classes": (
                settings.auth_password_required_character_classes
            ),
            "auth_password_breach_check": settings.auth_password_breach_check,
            "auth_password_breach_list_path_set": settings.auth_password_breach_list_path
            is not None,
            "rate_limit_auth_recovery_ip_requests": settings.rate_limit_auth_recovery_ip_requests,
            "rate_limit_auth_recovery_email_requests": (
                settings.rate_limit_auth_recovery_email_requests
            ),
            "rate_limit_auth_recovery_window_seconds": (
                settings.rate_limit_auth_recovery_window_seconds
            ),
            "rate_limit_auth_invitation_accept_ip_requests": (
                settings.rate_limit_auth_invitation_accept_ip_requests
            ),
            "email_capture_dir_set": settings.email_capture_dir is not None,
            # anchor: v090-A2
            "auth_mfa_enabled": settings.auth_mfa_enabled,
            "auth_mfa_issuer": settings.auth_mfa_issuer,
            "auth_mfa_totp_window_steps": settings.auth_mfa_totp_window_steps,
            "auth_mfa_challenge_ttl_seconds": settings.auth_mfa_challenge_ttl_seconds,
            "auth_mfa_max_attempts": settings.auth_mfa_max_attempts,
            "auth_mfa_encryption_key_set": settings.auth_mfa_encryption_key is not None,
            "auth_mfa_encryption_key_id": settings.auth_mfa_encryption_key_id,
            "auth_mfa_recovery_code_count": settings.auth_mfa_recovery_code_count,
            "auth_step_up_mode": settings.auth_step_up_mode,
            "auth_step_up_ttl_seconds": settings.auth_step_up_ttl_seconds,
            # anchor: v090-A3
            "sso_saml_require_signature": settings.sso_saml_require_signature,
            "sso_saml_allow_sha1": settings.sso_saml_allow_sha1,
            "sso_saml_allow_idp_initiated": settings.sso_saml_allow_idp_initiated,
            "sso_saml_clock_skew_seconds": settings.sso_saml_clock_skew_seconds,
            "sso_saml_request_ttl_seconds": settings.sso_saml_request_ttl_seconds,
            "sso_callback_token_in_url": settings.sso_callback_token_in_url,
            # anchor: v090-B1
            "stripe_secret_key_set": settings.stripe_secret_key is not None,
            "stripe_webhook_secret_set": settings.stripe_webhook_secret is not None,
            "stripe_webhook_secret_previous_set": (
                settings.stripe_webhook_secret_previous is not None
            ),
            "stripe_api_version": settings.stripe_api_version,
            "billing_webhook_tolerance_seconds": settings.billing_webhook_tolerance_seconds,
            "billing_grace_period_days": settings.billing_grace_period_days,
            "billing_fallback_plan_key_set": settings.billing_fallback_plan_key is not None,
            "billing_reconcile_interval_seconds": settings.billing_reconcile_interval_seconds,
            "billing_proration_behavior": settings.billing_proration_behavior,
            # anchor: v090-B2
            # anchor: v090-C1
            # anchor: v090-C2
            # anchor: v090-D1
            "tracing_propagate_to_hosts_set": bool(settings.tracing_propagate_to_hosts.strip()),
            "worker_metrics_compact_dead_files": settings.worker_metrics_compact_dead_files,
        },
        # General availability (1.0.0): booleans (``*_set``) and sanitized values only, never
        # secrets, keys, or URLs with credentials. Each task adds its keys after its anchor.
        "general_availability": {
            # anchor: v100-B1
            "sso_initiate_rate_limit_per_ip_per_minute": (
                settings.sso_initiate_rate_limit_per_ip_per_minute
            ),
            "sso_initiate_rate_limit_per_org_per_minute": (
                settings.sso_initiate_rate_limit_per_org_per_minute
            ),
            "billing_webhook_event_retention_days": settings.billing_webhook_event_retention_days,
            # v100-B2
            "sso_restrict_foreign_identity_sessions": (
                settings.sso_restrict_foreign_identity_sessions
            ),
            "team_restrict_foreign_identity_password_set": (
                settings.team_restrict_foreign_identity_password_set
            ),
            # anchor: v100-D2
            "status_page_probes_enabled": settings.status_page_probes_enabled,
            "status_page_probe_interval_seconds": settings.status_page_probe_interval_seconds,
            "status_page_probe_stale_seconds": settings.status_page_probe_stale_seconds,
        },
    }
