# Portability coverage

<!-- Generated from backend/app/domains/portability/registry. Do not edit by hand. -->
<!-- Regenerate: cd backend && .venv/bin/python scripts/generate_portability_coverage.py -->

How every database table travels in an organization archive (v1.7.0). Columns that are
not listed under column rules are exported as they are. `remap_user` columns are
translated through the identity map on import. `via` limits an identity table to rows
referenced by the exported organization's members. `set after import` values are forced
on every imported row whose secret was redacted or reissued. Secret columns are
dropped, redacted, or reissued; secrets are never exported.

Tables: 174. By scope: ephemeral 8, identity 4, instance 11, tenant 129, tenant_child 22. By policy: export 131, reference_only 5, skip 38.

| Table | Scope | Policy | Parent path | Column rules |
|---|---|---|---|---|
| `ab_experiment_runs` | tenant_child | export | `experiment_id` -> `ab_experiments` | remap_user: `triggered_by_id` |
| `ab_experiment_variant_runs` | tenant_child | export | `experiment_run_id` -> `ab_experiment_runs`; `experiment_id` -> `ab_experiments` | - |
| `ab_experiment_variants` | tenant_child | export | `experiment_id` -> `ab_experiments` | remap_user: `approved_by_id` |
| `ab_experiments` | tenant | export | - | remap_user: `created_by_id` |
| `activity_timeline_events` | tenant | export | - | - |
| `agent_approvals` | tenant | export | - | remap_user: `decided_by_user_id`, `requested_by_user_id` |
| `agent_runs` | tenant | export | - | remap_user: `user_id` |
| `agent_steps` | tenant | export | - | remap_user: `user_id` |
| `agent_tool_calls` | tenant | export | - | `arguments`: drop<br>remap_user: `user_id` |
| `agent_tool_policy_overrides` | tenant | export | - | remap_user: `updated_by_user_id` |
| `agent_trace_retention_policies` | tenant | export | - | remap_user: `updated_by_user_id` |
| `agent_trace_share_tokens` | tenant | export | - | `token_hash`: reissue<br>remap_user: `created_by_user_id` |
| `ai_activity_events` | tenant | skip | - | - |
| `ai_security_daily_stats` | tenant | skip | - | - |
| `ai_security_engine_state` | tenant | skip | - | - |
| `ai_security_issue_events` | tenant | skip | - | - |
| `ai_security_issue_notes` | tenant | export | - | remap_user: `author_user_id` |
| `ai_security_issues` | tenant | export | - | `agent_run_id`: drop<br>`chat_session_id`: drop<br>`correlation_key`: reissue<br>`last_event_sequence`: drop<br>`out_of_scope_resource_ids`: json_refs (`$[*]` -> `documents`)<br>`resource_ids`: json_refs (`$[*]` -> `documents`)<br>remap_user: `actor_user_id`, `assignee_user_id` |
| `ai_security_policies` | tenant | export | - | `thresholds`: json_refs (`$.topic_ids[*]` -> `content_detectors`)<br>remap_user: `created_by_id`, `updated_by_id` |
| `answer_shares` | tenant | export | - | `allowed_user_ids`: json_refs (`$[*]` -> `users`)<br>`password_hash`: drop<br>`token`: reissue<br>remap_user: `shared_by_user_id` |
| `api_keys` | tenant | export | - | `key_hash`: reissue<br>`key_prefix`: redact<br>`last_used_ip`: drop<br>remap_user: `created_by_id`<br>set after import: `status`='revoked' |
| `audit_logs` | tenant | export | - | `metadata`: drop<br>remap_user: `user_id` |
| `auth_one_time_tokens` | ephemeral | skip | - | `token_hash`: reissue<br>remap_user: `user_id` |
| `auth_refresh_sessions` | ephemeral | skip | - | `refresh_token_hash`: reissue<br>`refresh_token_jti`: reissue<br>remap_user: `user_id` |
| `authorization_conflicts` | tenant | export | - | remap_user: `user_id` |
| `authorization_decision_logs` | tenant | export | - | remap_user: `user_id` |
| `automation_org_settings` | tenant | skip | - | - |
| `automation_result_parts` | tenant | skip | - | - |
| `automation_result_reads` | tenant | skip | - | remap_user: `user_id` |
| `automation_result_sources` | tenant | skip | - | - |
| `automation_results` | tenant | skip | - | remap_user: `owner_id` |
| `automation_runs` | tenant | skip | - | - |
| `automation_seen_documents` | tenant | skip | - | - |
| `automations` | tenant | export | - | `idempotency_key`: drop<br>`last_fingerprint`: drop<br>`last_news_at`: drop<br>`last_outcome_code`: drop<br>`last_run_at`: drop<br>`last_success_at`: drop<br>`memory`: drop<br>`next_run_at`: drop<br>`request_hash`: drop<br>`settings`: json_refs (`$.scope.collection_ids[*]` -> `collections`, `$.scope.document_ids[*]` -> `documents`, `$.scope.connection_ids[*]` -> `connector_connections`)<br>remap_user: `owner_id`<br>set after import: `pause_reason`='imported', `status`='paused' |
| `billing_customers` | instance | skip | - | - |
| `billing_invoices` | instance | skip | - | - |
| `billing_plans` | instance | reference_only | - | - |
| `billing_subscriptions` | instance | skip | - | - |
| `billing_webhook_events` | instance | skip | - | - |
| `bot_installations` | tenant | export | - | `bot_token_algorithm`: drop<br>`bot_token_expires_at`: drop<br>`bot_token_fingerprint`: drop<br>`bot_token_key_id`: drop<br>`bot_token_scopes`: drop<br>`config`: drop<br>`encrypted_bot_token`: drop<br>remap_user: `installed_by_user_id`<br>set after import: `status`='disabled' |
| `bot_user_mappings` | tenant | export | - | remap_user: `created_by_user_id`, `rudix_user_id` |
| `chat_messages` | tenant_child | export | `chat_session_id` -> `chat_sessions` | - |
| `chat_sessions` | tenant | export | - | remap_user: `user_id` |
| `chat_shares` | tenant | export | - | `token`: reissue<br>remap_user: `shared_by_user_id` |
| `citations` | tenant_child | export | `chat_message_id` -> `chat_messages`; `chat_session_id` -> `chat_sessions` | - |
| `collection_access_grants` | tenant_child | export | `collection_id` -> `collections` | remap_user: `granted_by_id` |
| `collection_ai_response_policy_overrides` | tenant_child | export | `collection_id` -> `collections` | remap_user: `updated_by_id` |
| `collection_documents` | tenant_child | export | `collection_id` -> `collections` | - |
| `collections` | tenant | export | - | remap_user: `owner_id`, `review_owner_id` |
| `connector_account_links` | tenant | skip | - | remap_user: `user_id` |
| `connector_connections` | tenant | export | - | `auth_config`: redact<br>`sync_cursor`: drop<br>remap_user: `created_by_user_id` |
| `connector_credentials` | tenant | export | - | `encrypted_payload`: redact<br>`encryption_key_id`: redact<br>`metadata`: drop<br>`scopes`: drop<br>`secret_fingerprint`: reissue<br>set after import: `is_current`=False, `status`='revoked' |
| `connector_oauth_states` | ephemeral | skip | - | `state_hash`: reissue<br>remap_user: `created_by_user_id` |
| `connector_permission_reviews` | tenant | export | - | remap_user: `reviewed_by_user_id` |
| `connector_providers` | instance | reference_only | - | - |
| `connector_sync_conflicts` | tenant | export | - | remap_user: `resolved_by_user_id` |
| `connector_sync_jobs` | tenant | export | - | - |
| `connector_sync_runs` | tenant | export | - | - |
| `contact_submissions` | instance | skip | - | - |
| `content_detectors` | tenant | export | - | remap_user: `created_by_id`, `updated_by_id` |
| `content_findings` | tenant | export | - | remap_user: `reviewed_by_id` |
| `custom_role_permissions` | tenant_child | export | `custom_role_id` -> `custom_roles` | - |
| `custom_roles` | tenant | export | - | remap_user: `created_by_id` |
| `data_scan_policies` | tenant | export | - | `collection_ids`: json_refs (`$[*]` -> `collections`)<br>`detector_ids`: json_refs (`$[*]` -> `content_detectors`)<br>`source_ids`: json_refs (`$[*]` -> `external_sources`)<br>remap_user: `created_by_id`, `updated_by_id` |
| `data_scan_runs` | tenant | skip | - | remap_user: `requested_by_id` |
| `data_scope_assignments` | tenant | export | - | remap_user: `created_by_id` |
| `data_scope_labels` | tenant | export | - | remap_user: `created_by_id` |
| `data_scope_metadata_rules` | tenant | export | - | - |
| `document_chunks` | tenant_child | export | `document_id` -> `documents` | `fts_vector`: drop<br>`organization_id`: target_org<br>`qdrant_point_id`: drop<br>`text_search_vector`: drop |
| `document_link_keys` | tenant | skip | - | - |
| `document_metadata` | tenant | export | - | - |
| `document_pages` | tenant_child | export | `document_id` -> `documents` | - |
| `document_processing_stages` | tenant | export | - | - |
| `document_references` | tenant | export | - | remap_user: `reviewer_id` |
| `document_relations` | tenant | skip | - | - |
| `document_stage_artifacts` | tenant | export | - | - |
| `document_versions` | tenant | export | - | remap_user: `created_by_user_id` |
| `documents` | tenant | export | - | `storage_bucket`: object_ref<br>`storage_object_key`: object_ref<br>remap_user: `review_owner_id`, `trusted_by_id`, `uploaded_by_user_id` |
| `email_delivery_logs` | tenant | export | - | remap_user: `user_id` |
| `evaluation_calibration_examples` | tenant | export | - | remap_user: `created_by_id` |
| `evaluation_dataset_versions` | tenant_child | export | `evaluation_set_id` -> `evaluation_sets` | `snapshot`: json_refs (`$.questions[*].id` -> `evaluation_questions`, `$.questions[*].expected_document_id` -> `documents`, `$.questions[*].expected_sources[*].document_id` -> `documents`, `$.questions[*].expected_sources[*].document_version_id` -> `document_versions`, `$.questions[*].expected_sources[*].chunk_id` -> `document_chunks`)<br>remap_user: `published_by_id` |
| `evaluation_item_reviews` | tenant | export | - | remap_user: `reviewer_id` |
| `evaluation_judge_cache` | tenant | skip | - | - |
| `evaluation_judge_calibrations` | tenant | skip | - | - |
| `evaluation_questions` | tenant_child | export | `evaluation_set_id` -> `evaluation_sets` | `expected_sources`: json_refs (`$[*].document_id` -> `documents`, `$[*].document_version_id` -> `document_versions`, `$[*].chunk_id` -> `document_chunks`)<br>remap_user: `owner_id` |
| `evaluation_reference_runs` | tenant | export | - | remap_user: `pinned_by_id` |
| `evaluation_results` | tenant_child | export | `evaluation_run_id` -> `evaluation_runs`; `evaluation_set_id` -> `evaluation_sets` | `organization_id`: target_org |
| `evaluation_run_items` | tenant | export | - | - |
| `evaluation_runs` | tenant_child | export | `evaluation_set_id` -> `evaluation_sets` | `idempotency_key`: drop<br>`organization_id`: target_org |
| `evaluation_schedules` | tenant | skip | - | remap_user: `owner_id` |
| `evaluation_sets` | tenant | export | - | remap_user: `owner_id` |
| `external_group_members` | tenant | skip | - | - |
| `external_item_access` | tenant | skip | - | - |
| `external_item_readers` | tenant | skip | - | - |
| `external_item_tombstones` | tenant | export | - | - |
| `external_items` | tenant | export | - | - |
| `external_principals` | tenant | skip | - | - |
| `external_sources` | tenant | export | - | `config`: drop<br>`sync_cursor`: drop |
| `failed_job_audit_logs` | ephemeral | skip | - | remap_user: `performed_by_id` |
| `failed_jobs` | ephemeral | skip | - | - |
| `feature_permissions` | instance | reference_only | - | remap_user: `created_by_user_id` |
| `feedback_review_items` | tenant | export | - | remap_user: `reviewer_id` |
| `incident_notes` | tenant | export | - | remap_user: `created_by_id` |
| `incidents` | tenant | export | - | remap_user: `created_by_id` |
| `message_feedback` | tenant | export | - | remap_user: `user_id` |
| `metadata_audit_log` | tenant | export | - | remap_user: `changed_by_id` |
| `metadata_fields` | tenant | export | - | - |
| `notifications` | tenant | export | - | remap_user: `user_id` |
| `org_ai_response_policies` | tenant | export | - | remap_user: `created_by_id`, `updated_by_id` |
| `org_ai_security_settings` | tenant | export | - | remap_user: `updated_by_id` |
| `org_domain_verifications` | tenant | export | - | `verification_token`: reissue<br>remap_user: `created_by_id` |
| `org_embedding_generation_documents` | tenant | export | - | - |
| `org_embedding_generations` | tenant | export | - | remap_user: `requested_by_id` |
| `org_feature_flag_overrides` | tenant | export | - | remap_user: `overridden_by_user_id` |
| `org_freshness_policies` | tenant | export | - | - |
| `org_login_policies` | tenant | export | - | remap_user: `updated_by_id` |
| `org_mcp_policies` | tenant | export | - | `allowed_collections`: json_refs (`$[*]` -> `collections`)<br>remap_user: `updated_by_user_id` |
| `org_model_profile_change_log` | tenant | export | - | remap_user: `changed_by_id` |
| `org_model_profiles` | tenant | export | - | remap_user: `updated_by_id` |
| `org_model_provider_change_log` | tenant | export | - | remap_user: `changed_by_id` |
| `org_model_provider_settings` | tenant | export | - | remap_user: `updated_by_id` |
| `org_observability_settings` | tenant | export | - | `encrypted_langfuse_public_key`: redact<br>`encrypted_langfuse_secret_key`: redact<br>`encryption_algorithm`: redact<br>`encryption_key_id`: redact<br>`public_key_last4`: redact<br>remap_user: `updated_by_id` |
| `org_provider_credential_events` | tenant | export | - | `secret_fingerprint`: drop<br>remap_user: `actor_user_id` |
| `org_provider_credentials` | tenant | export | - | `encrypted_secret`: redact<br>`encryption_key_id`: redact<br>`secret_fingerprint`: redact<br>`secret_last4`: redact<br>remap_user: `created_by_id`, `updated_by_id`<br>set after import: `status`='revoked' |
| `org_quota_change_log` | tenant | export | - | remap_user: `changed_by_id` |
| `org_quota_override` | tenant | export | - | remap_user: `created_by_id`, `target_user_id` |
| `org_quota_policy` | tenant | export | - | remap_user: `updated_by_id` |
| `org_quota_usage` | tenant | export | - | - |
| `org_scim_configs` | tenant | export | - | `token_hash`: reissue<br>`token_hint`: redact<br>remap_user: `created_by_id`, `updated_by_id` |
| `org_sso_configs` | tenant | export | - | remap_user: `created_by_id`, `updated_by_id` |
| `org_workflows` | tenant | export | - | remap_user: `created_by_id` |
| `organization_chunking_profiles` | tenant | export | - | remap_user: `created_by_user_id`, `updated_by_user_id` |
| `organization_governance_policies` | tenant | export | - | `external_mcp_servers`: drop<br>remap_user: `updated_by_user_id` |
| `organization_invitations` | ephemeral | skip | - | `token_hash`: reissue<br>remap_user: `accepted_by_user_id`, `invited_by_user_id`, `revoked_by_user_id` |
| `organization_members` | identity | export | - | remap_user: `user_id` |
| `organizations` | tenant | export | - | `lifecycle_state`: drop |
| `outbox_messages` | ephemeral | skip | - | - |
| `pipeline_events` | tenant_child | export | `pipeline_run_id` -> `pipeline_runs` | - |
| `pipeline_runs` | tenant | export | - | - |
| `policy_evaluation_logs` | tenant | export | - | remap_user: `user_id` |
| `prompt_template_versions` | tenant_child | export | `prompt_template_id` -> `prompt_templates` | remap_user: `created_by_id`, `published_by_id`, `reviewed_by_id` |
| `prompt_templates` | tenant | export | - | remap_user: `created_by_id`, `updated_by_id` |
| `quality_gate_runs` | tenant_child | export | `quality_gate_id` -> `quality_gates` | remap_user: `overridden_by_id`, `triggered_by_id` |
| `quality_gates` | tenant | export | - | remap_user: `created_by_id` |
| `query_knowledge_gaps` | tenant | export | - | - |
| `rag_profile_collection_overrides` | tenant | export | - | remap_user: `created_by_id` |
| `rag_profile_versions` | tenant_child | export | `rag_profile_id` -> `rag_profiles` | remap_user: `changed_by_id` |
| `rag_profiles` | tenant | export | - | remap_user: `created_by_id`, `updated_by_id` |
| `report_events` | tenant | export | - | remap_user: `user_id` |
| `resource_access_denies` | tenant | export | - | remap_user: `created_by_user_id`, `user_id` |
| `resource_access_grants` | tenant | export | - | remap_user: `created_by_user_id`, `user_id` |
| `role_permissions` | instance | reference_only | - | remap_user: `created_by_user_id` |
| `safety_eval_cases` | tenant | export | - | - |
| `safety_eval_results` | tenant_child | export | `safety_eval_run_id` -> `safety_eval_runs` | - |
| `safety_eval_runs` | tenant | export | - | - |
| `service_account_tokens` | tenant | export | - | `last_used_ip`: drop<br>`token_hash`: reissue<br>`token_prefix`: redact<br>remap_user: `created_by_id`<br>set after import: `status`='revoked' |
| `service_accounts` | tenant | export | - | remap_user: `created_by_id` |
| `source_acl_mappings` | tenant | export | - | remap_user: `user_id` |
| `source_documents` | tenant | export | - | remap_user: `review_owner_id` |
| `source_references` | tenant | export | - | - |
| `usage_events` | tenant | export | - | `metadata`: drop<br>remap_user: `user_id` |
| `user_memory_preferences` | tenant | export | - | remap_user: `user_id` |
| `user_mfa_factors` | identity | skip | - | `encrypted_secret`: redact<br>`secret_algorithm`: redact<br>`secret_key_id`: redact<br>remap_user: `user_id` |
| `user_mfa_recovery_codes` | identity | skip | - | `code_hash`: reissue<br>remap_user: `user_id` |
| `user_notification_preferences` | tenant | export | - | remap_user: `user_id` |
| `users` | identity | export | - | `account_locked_at`: drop<br>`account_locked_until`: drop<br>`avatar_url`: object_ref<br>`email_verified_at`: drop<br>`external_auth_id`: reissue<br>`failed_login_attempts`: drop<br>`hashed_password`: drop<br>`organization_id`: target_org<br>`password_changed_at`: drop<br>`password_state`: drop<br>`scim_external_id`: drop<br>via: `organization_members.user_id` (members only)<br>set after import: `provisioned_by`='manual' |
| `vector_index_generation_documents` | instance | skip | - | - |
| `vector_index_generations` | instance | reference_only | - | - |
| `verified_answer_citations` | tenant_child | export | `verified_answer_id` -> `verified_answers` | - |
| `verified_answer_versions` | tenant_child | export | `verified_answer_id` -> `verified_answers` | remap_user: `changed_by_id` |
| `verified_answers` | tenant | export | - | remap_user: `approved_by_id`, `created_by_id`, `owner_id` |
| `webhook_deliveries` | tenant | export | - | `payload`: drop |
| `webhooks` | tenant | export | - | `encrypted_secret`: drop<br>`encryption_algorithm`: drop<br>`encryption_key_id`: drop<br>`secret_fingerprint`: drop<br>`secret_hash`: reissue<br>`secret_prefix`: redact<br>remap_user: `created_by_id`<br>set after import: `status`='disabled' |
| `workspace_portability_jobs` | ephemeral | skip | - | `archive_object_key`: drop<br>remap_user: `created_by_user_id` |

Exported tables: 131.
