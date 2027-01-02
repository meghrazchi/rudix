from fastapi import APIRouter, Depends

from app.auth.dependencies import get_current_principal
from app.interfaces.http import (
    ab_testing,
    admin,
    admin_access_debugger,
    admin_agent_policy,
    admin_ai_response_policy,
    admin_api_keys,
    admin_automations,
    admin_chat_tools,
    admin_chunking_profiles,
    admin_conflicts,
    admin_documents,
    admin_email,
    admin_feature_flags,
    admin_freshness,
    admin_governance,
    admin_graph_entities,
    admin_graph_observability,
    admin_graph_provenance,
    admin_graph_references,
    admin_graph_relation_ops,
    admin_graph_relations,
    admin_graph_schema,
    admin_mcp,
    admin_metadata,
    admin_onboarding,
    admin_org_memory,
    admin_permissions,
    admin_permissions_access,
    admin_portability,
    admin_portability_full,
    admin_roles,
    admin_scim,
    admin_service_accounts,
    admin_source_health,
    admin_sso,
    admin_status,
    admin_troubleshooting_bundle,
    admin_trust_analytics,
    admin_usage_adoption,
    admin_vector_index,
    admin_webhooks,
    agent_runs,
    agent_workflow_runs,
    agent_workflows,
    ai_security_insights,
    ai_security_issues,
    ai_security_policies,
    ai_security_settings,
    analytics,
    auth,
    auth_account,
    automation_results,
    automations,
    billing,
    billing_subscription,
    billing_webhooks,
    bots,
    chat,
    chat_ws_ticket,
    collections,
    connector_access,
    connector_account_links,
    connector_discovery,
    connector_key_sign_in,
    connector_platform,
    connector_setup,
    connector_sync,
    connectors,
    content_detectors,
    data_scan,
    data_scopes,
    document_passages,
    document_relations,
    documents,
    evaluation_calibration,
    evaluation_reference,
    evaluation_run_actions,
    evaluation_run_items,
    evaluation_schedules,
    evaluation_set_export,
    evaluation_sets,
    evaluations,
    events,
    failed_jobs,
    feature_flags,
    feedback_review,
    graph_explorer,
    graph_health,
    langfuse_diagnostics,
    metrics,
    model_profiles,
    model_provider_diagnostics,
    model_provider_settings,
    notifications,
    observability,
    org_memory,
    org_settings,
    pipeline,
    profile,
    prompt_templates,
    provider_observability,
    public_contact,
    public_status,
    quality_gates,
    query_analytics,
    quotas,
    rag_profiles,
    reports,
    safety_evals,
    scim,
    security_settings,
    team,
    team_invitations,
    verified_answers,
    web_vitals,
)

from . import health

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(metrics.router)
api_router.include_router(auth.router)
api_router.include_router(scim.router)
api_router.include_router(bots.public_router)
# WebSocket chat endpoint must be registered outside protected_router so that
# FastAPI does not try to inject get_current_principal as an HTTP dependency
# during the WebSocket upgrade (browsers cannot send Authorization headers).
api_router.include_router(chat.ws_router)

protected_router = APIRouter(dependencies=[Depends(get_current_principal)])
protected_router.include_router(documents.router)
protected_router.include_router(document_passages.router)
protected_router.include_router(document_relations.router)
protected_router.include_router(collections.router)
protected_router.include_router(collections.documents_router)
# 1.9.0 (AI Protect): scope labels (R19-01).
protected_router.include_router(data_scopes.router)
protected_router.include_router(data_scopes.collections_router)
# R19-02: retention settings.
protected_router.include_router(ai_security_settings.router)
protected_router.include_router(ai_security_policies.router)
protected_router.include_router(ai_security_issues.router)
protected_router.include_router(ai_security_insights.router)
protected_router.include_router(content_detectors.router)
protected_router.include_router(data_scan.router)
api_router.include_router(connectors.public_router)
api_router.include_router(team_invitations.public_router)
api_router.include_router(agent_runs.public_trace_router)
api_router.include_router(public_contact.router)
api_router.include_router(public_status.router)
api_router.include_router(web_vitals.router)
# Product completeness (0.9.0): public routers, one anchor per task.
# anchor: v090-A1
api_router.include_router(auth_account.router)
# anchor: v090-A2
from app.interfaces.http import auth_mfa, security_sessions, team_mfa, team_reactivate  # noqa: E402

api_router.include_router(auth_mfa.public_router)
# anchor: v090-A3
from app.interfaces.http import auth_sso, scim_discovery  # noqa: E402

api_router.include_router(auth_sso.router)
api_router.include_router(scim_discovery.router)
# anchor: v090-B1
api_router.include_router(billing_webhooks.router)
# anchor: v090-B2
# anchor: v090-C1
# anchor: v090-C2
# anchor: v090-D1
protected_router.include_router(connector_platform.router)
protected_router.include_router(connector_discovery.router)
# Before the routes with a connection id, which would take "account-links" for one.
protected_router.include_router(connector_account_links.router)
protected_router.include_router(connectors.router)
protected_router.include_router(connector_access.router)
protected_router.include_router(connector_key_sign_in.router)
protected_router.include_router(connector_setup.router)
protected_router.include_router(connector_sync.router)
protected_router.include_router(chat.router)
protected_router.include_router(chat_ws_ticket.router)
protected_router.include_router(agent_runs.router)
protected_router.include_router(agent_runs.admin_trace_router)
protected_router.include_router(ab_testing.router)
protected_router.include_router(evaluation_sets.router)
protected_router.include_router(evaluation_set_export.router)
protected_router.include_router(evaluations.router)
protected_router.include_router(evaluation_run_actions.router)
protected_router.include_router(evaluation_run_items.router)
protected_router.include_router(evaluation_schedules.router)
# AU-05: automations; the results router first, its paths would match an automation ID.
protected_router.include_router(automation_results.router)
protected_router.include_router(automations.router)
protected_router.include_router(admin_automations.router)
protected_router.include_router(evaluation_calibration.router)
protected_router.include_router(evaluation_reference.router)
protected_router.include_router(pipeline.router)
protected_router.include_router(prompt_templates.router)
protected_router.include_router(notifications.router)
protected_router.include_router(feedback_review.router)
protected_router.include_router(quality_gates.router)
protected_router.include_router(query_analytics.router)
protected_router.include_router(model_provider_settings.router)
protected_router.include_router(model_profiles.router)
protected_router.include_router(model_provider_diagnostics.router)
protected_router.include_router(quotas.admin_router)
protected_router.include_router(quotas.user_router)
protected_router.include_router(rag_profiles.router)
protected_router.include_router(safety_evals.router)
protected_router.include_router(admin.router)
protected_router.include_router(analytics.router)
protected_router.include_router(reports.router)
protected_router.include_router(observability.router)
protected_router.include_router(provider_observability.router)
protected_router.include_router(langfuse_diagnostics.router)
protected_router.include_router(graph_health.router)
protected_router.include_router(graph_explorer.router)
protected_router.include_router(admin_graph_schema.router)
protected_router.include_router(admin_graph_observability.router)
protected_router.include_router(admin_graph_entities.router)
protected_router.include_router(admin_graph_provenance.router)
protected_router.include_router(admin_graph_relation_ops.router)
protected_router.include_router(admin_graph_relations.router)
protected_router.include_router(admin_graph_references.router)
protected_router.include_router(failed_jobs.router)
protected_router.include_router(admin_status.router)
protected_router.include_router(admin_sso.router)
protected_router.include_router(admin_scim.router)
protected_router.include_router(admin_documents.router)
protected_router.include_router(admin_governance.router)
protected_router.include_router(admin_agent_policy.router)
protected_router.include_router(admin_feature_flags.router)
protected_router.include_router(admin_chunking_profiles.router)
protected_router.include_router(admin_roles.router)
protected_router.include_router(admin_permissions.router)
protected_router.include_router(admin_permissions_access.router)
protected_router.include_router(admin_portability.router)
protected_router.include_router(admin_portability_full.router)
protected_router.include_router(admin_portability_full.imports_router)
protected_router.include_router(admin_conflicts.router)
protected_router.include_router(admin_access_debugger.router)
protected_router.include_router(admin_api_keys.router)
protected_router.include_router(admin_service_accounts.router)
protected_router.include_router(admin_webhooks.router)
protected_router.include_router(admin_mcp.router)
protected_router.include_router(admin_onboarding.router)
protected_router.include_router(bots.admin_router)
protected_router.include_router(admin_email.router)
protected_router.include_router(team.router)
protected_router.include_router(team_invitations.router)
protected_router.include_router(profile.router)
protected_router.include_router(security_settings.router)
protected_router.include_router(org_settings.router)
protected_router.include_router(billing.router)
protected_router.include_router(feature_flags.router)
protected_router.include_router(verified_answers.router)
protected_router.include_router(admin_metadata.router)
protected_router.include_router(admin_ai_response_policy.router)
protected_router.include_router(admin_freshness.router)
protected_router.include_router(admin_trust_analytics.router)
protected_router.include_router(admin_source_health.router)
protected_router.include_router(admin_usage_adoption.router)
protected_router.include_router(admin_vector_index.router)
protected_router.include_router(admin_troubleshooting_bundle.router)
protected_router.include_router(admin_chat_tools.router)
protected_router.include_router(admin_org_memory.router)
protected_router.include_router(agent_workflows.router)
protected_router.include_router(agent_workflow_runs.router)
protected_router.include_router(org_memory.router)
protected_router.include_router(events.router)
# Product completeness (0.9.0): protected routers, one anchor per task.
# anchor: v090-A1
# anchor: v090-A2
protected_router.include_router(auth_mfa.router)
protected_router.include_router(team_mfa.router)
protected_router.include_router(team_reactivate.router)
protected_router.include_router(security_sessions.router)
# anchor: v090-A3
# anchor: v090-B1
protected_router.include_router(billing_subscription.router)
# anchor: v090-B2
from app.interfaces.http import admin_usage_stage_costs  # noqa: E402

protected_router.include_router(admin_usage_stage_costs.router)
# anchor: v090-C1
from app.interfaces.http import bots_admin_scopes  # noqa: E402

protected_router.include_router(bots_admin_scopes.router)
# anchor: v090-C2
# anchor: v090-D1
# 1.1.0 (R11-09): password re-authentication and organization model keys (owner only).
from app.interfaces.http import auth_reauth, model_credentials  # noqa: E402

protected_router.include_router(auth_reauth.router)
# 1.1.0 (R11-10): an organization's own Langfuse project; before ``/model-credentials/{provider}``.
from app.interfaces.http import model_credentials_observability  # noqa: E402

protected_router.include_router(model_credentials_observability.router)
protected_router.include_router(model_credentials.router)

api_router.include_router(protected_router)
