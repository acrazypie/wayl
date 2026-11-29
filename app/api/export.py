import re

from flask import Response, g, request
from flask_restful import Resource

from app.api.music import find_playlist
from app.services.m3u import build_m3u
from app.utility import auth_required

MAX_PATH_ARG = 300


def _filename(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip()[:60]
    return f"{safe or 'playlist'}.m3u"


class PlaylistM3U(Resource):
    """Owner-only M3U of a playlist's songs that you own. Private playlists look missing to others."""

    @auth_required
    def get(self, playlist_id):
        playlist, error = find_playlist(playlist_id, write=True)
        if error:
            return error
        replace_from = (request.args.get("from") or "")[:MAX_PATH_ARG] or None
        replace_to = (request.args.get("to") or "")[:MAX_PATH_ARG] or None
        text, exported, skipped = build_m3u(playlist, g.current_user.id, replace_from, replace_to)
        response = Response(text, mimetype="audio/x-mpegurl")
        response.headers["Content-Disposition"] = f'attachment; filename="{_filename(playlist.name)}"'
        response.headers["X-Exported"] = str(exported)
        response.headers["X-Skipped"] = str(skipped)
        return response
