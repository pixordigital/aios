from fastapi import APIRouter

from .agents import router as agents_router
from .analytics import router as analytics_router
from .auth import router as auth_router
from .channels import router as channels_router
from .conversations import router as conversations_router
from .teams import router as teams_router
from .tools import router as tools_router
from aios.config import settings
from .billing import router as billing_router
from .files import router as files_router
from .admin_api import router as admin_api_router
from .business_execution import router as business_execution_router
from .business_runs import router as business_runs_router
from .missions import mission_control_router, router as missions_router
from .finance_sor import router as finance_sor_router
from .ws import router as ws_router
from .approvals import router as approvals_router
from .skills import router as skills_router
from .library import router as library_router
from .rubrics import router as rubrics_router
from .threads import router as threads_router
from .meta import router as meta_router
from .meta_webhook import router as meta_webhook_router
from aios.integrations.arvo.routes import router as arvo_router
from .workflows import router as workflows_router
from ..metrics import router as metrics_router
from .versions import router as versions_router
from .mcp import router as mcp_router
from .promptlab import router as promptlab_router
from .secrets import router as secrets_router
from .eval import router as eval_router
from .gdpr import router as gdpr_router
from .automations import router as automations_router
from .routines import router as routines_router
from .knowledge import router as knowledge_router
from .integrations import router as integrations_router
from .dev import router as dev_router
from .privacy import router as privacy_router
from .security import router as security_router
from .crm2 import router as crm_router
from .voice import router as voice_router
from .license import router as license_router
from .whatsapp import router as whatsapp_router
from .agent_db import router as agent_db_router
from .swarm import router as swarm_router
from .sparc import router as sparc_router
from .ocp import router as ocp_router
from .prospect_crawl import router as prospect_crawl_router
from .capabilities import router as capabilities_router
from .innovation import router as innovation_router
from .lia import router as lia_router
from .slack import router as slack_router
from .model_intelligence import router as models_router
from .second_brain import router as second_brain_router
from .operator_inbox import router as operator_inbox_router
from .context import router as context_router

api_router = APIRouter()
api_router.include_router(whatsapp_router)
api_router.include_router(context_router)
api_router.include_router(agent_db_router)
api_router.include_router(swarm_router)
api_router.include_router(sparc_router)
api_router.include_router(ocp_router)
api_router.include_router(prospect_crawl_router)
api_router.include_router(capabilities_router)
api_router.include_router(innovation_router)
api_router.include_router(lia_router)
api_router.include_router(slack_router)
api_router.include_router(models_router)
api_router.include_router(second_brain_router)
api_router.include_router(crm_router)
api_router.include_router(voice_router)
api_router.include_router(license_router)
api_router.include_router(dev_router)
api_router.include_router(privacy_router)
api_router.include_router(security_router)
api_router.include_router(integrations_router)
api_router.include_router(knowledge_router)
api_router.include_router(automations_router)
api_router.include_router(routines_router)
api_router.include_router(auth_router)
api_router.include_router(agents_router)
api_router.include_router(versions_router)
api_router.include_router(promptlab_router)
api_router.include_router(mcp_router)
api_router.include_router(secrets_router)
api_router.include_router(eval_router)
api_router.include_router(gdpr_router)
api_router.include_router(teams_router)
api_router.include_router(workflows_router)
api_router.include_router(conversations_router)
api_router.include_router(channels_router)
api_router.include_router(tools_router)
api_router.include_router(analytics_router)
if settings.billing_enabled:
    api_router.include_router(billing_router)
api_router.include_router(files_router)
api_router.include_router(admin_api_router)
api_router.include_router(business_execution_router)
api_router.include_router(business_runs_router)
api_router.include_router(missions_router)
api_router.include_router(mission_control_router)
api_router.include_router(finance_sor_router)
api_router.include_router(ws_router)
api_router.include_router(approvals_router)
api_router.include_router(skills_router)
api_router.include_router(library_router)
api_router.include_router(rubrics_router)
api_router.include_router(threads_router)
api_router.include_router(meta_router)
api_router.include_router(meta_webhook_router)
api_router.include_router(arvo_router)
api_router.include_router(metrics_router)  # Expose /metrics endpoint
api_router.include_router(operator_inbox_router)
