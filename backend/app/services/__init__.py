"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.workshop import WorkshopService
from app.services.lineage import LineageService
from app.services.technique import TechniqueService
from app.services.apprentice import ApprenticeService
from app.services.artifact import ArtifactService
from app.services.exhibition import ExhibitionService
from app.services.review import ReviewService
from app.services.funding import FundingService
from app.services.funding_deferral import FundingDeferralService
from app.services.funding_request import FundingRequestService
from app.services.training import TrainingService
from app.services.assessment import AssessmentService
from app.services.media import MediaService
from app.services.archive import ArchiveService
from app.services.exchange import ExchangeService
from app.services.comparison import ComparisonService
from app.services.material import MaterialService
from app.services.tool_maintenance import ToolMaintenanceService
from app.services.publish import PublishService
from app.services.community import CommunityService

SERVICES: dict[str, BaseModuleService] = {
    "workshop": WorkshopService(),
    "lineage": LineageService(),
    "technique": TechniqueService(),
    "apprentice": ApprenticeService(),
    "artifact": ArtifactService(),
    "exhibition": ExhibitionService(),
    "review": ReviewService(),
    "funding": FundingService(),
    "funding_deferral": FundingDeferralService(),
    "funding_request": FundingRequestService(),
    "training": TrainingService(),
    "assessment": AssessmentService(),
    "media": MediaService(),
    "archive": ArchiveService(),
    "exchange": ExchangeService(),
    "comparison": ComparisonService(),
    "material": MaterialService(),
    "tool_maintenance": ToolMaintenanceService(),
    "publish": PublishService(),
    "community": CommunityService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
