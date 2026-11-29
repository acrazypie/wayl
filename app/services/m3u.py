"""M3U playlist export for the songs you actually own.

Only songs with a file on one of the owner's connected servers can be written, since a player
needs a real file. Other songs are counted as skipped. Paths are the server's paths; `replace_from`
and `replace_to` rewrite the start of each path so the file works on a device where the music is
mounted elsewhere (e.g. "/music/" -> "/storage/emulated/0/Music/").
"""

from __future__ import annotations

from app.models.music import PlaylistSong
from app.models.server import MediaServer, ServerTrack


def build_m3u(playlist, owner_id: int, replace_from: str | None = None, replace_to: str | None = None):
    """Return (m3u_text, exported_count, skipped_count)."""
    entries = (
        PlaylistSong.query.filter_by(playlist_id=playlist.id).order_by(PlaylistSong.id).all()
    )
    song_ids = [e.song_id for e in entries]
    owned: dict[int, ServerTrack] = {}
    if song_ids:
        tracks = (
            ServerTrack.query.join(MediaServer, MediaServer.id == ServerTrack.server_id)
            .filter(
                MediaServer.user_id == owner_id,
                ServerTrack.song_id.in_(song_ids),
                ServerTrack.file_path.isnot(None),
            )
            .order_by(ServerTrack.id)
            .all()
        )
        for track in tracks:
            owned.setdefault(track.song_id, track)  # first file wins if the song is on two servers

    lines = ["#EXTM3U"]
    exported = skipped = 0
    for entry in entries:
        track = owned.get(entry.song_id)
        if track is None:
            skipped += 1
            continue
        path = track.file_path
        if replace_from and path.startswith(replace_from):
            path = (replace_to or "") + path[len(replace_from):]
        lines.append(f"#EXTINF:{track.duration or -1},{track.artist} - {track.title}")
        lines.append(path)
        exported += 1
    return "\n".join(lines) + "\n", exported, skipped
