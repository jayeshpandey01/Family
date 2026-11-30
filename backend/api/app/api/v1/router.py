from fastapi import APIRouter

from app.api.v1.system import router as system_router
from app.modules.agent.router import agent_workspaces_router, conversations_router
from app.modules.agent.router import router as agent_router
from app.modules.avatar.router import avatar_workspaces_router
from app.modules.avatar.router import router as avatar_router
from app.modules.identity.router import router as identity_router
from app.modules.identity.router import workspaces_router
from app.modules.media.router import canonical_media_router, media_workspaces_router
from app.modules.media.router import router as media_router
from app.modules.memory.router import canonical_memory_router, memory_workspaces_router
from app.modules.memory.router import router as memory_router
from app.modules.voice.router import canonical_voice_router, voice_workspaces_router
from app.modules.voice.router import router as voice_router

v1_router = APIRouter(prefix="/v1")

v1_router.include_router(system_router)
v1_router.include_router(identity_router)
v1_router.include_router(workspaces_router)
v1_router.include_router(media_router)
v1_router.include_router(canonical_media_router)
v1_router.include_router(media_workspaces_router)
v1_router.include_router(memory_router)
v1_router.include_router(canonical_memory_router)
v1_router.include_router(memory_workspaces_router)
v1_router.include_router(agent_router)
v1_router.include_router(agent_workspaces_router)
v1_router.include_router(conversations_router)
v1_router.include_router(voice_router)
v1_router.include_router(canonical_voice_router)
v1_router.include_router(voice_workspaces_router)
v1_router.include_router(avatar_router)
v1_router.include_router(avatar_workspaces_router)
