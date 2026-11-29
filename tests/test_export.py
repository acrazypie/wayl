import uuid

from app.models import db
from app.models.music import Artist, Playlist, PlaylistSong, Song
from app.models.server import MediaServer, ServerTrack
from app.services.media.plex import PlexClient
from app.services.media.subsonic import SubsonicClient


def owned_song(user, title, artist_name, *, file_path="/music/Artist/track.flac", server_user=None):
    artist = Artist(name=artist_name)
    db.session.add(artist)
    db.session.flush()
    song = Song(mbid=str(uuid.uuid4()), title=title, artist_id=artist.id, duration=200)
    db.session.add(song)
    db.session.flush()
    if file_path is not None:
        server = MediaServer.query.filter_by(user_id=user.id).first() or MediaServer(
            user_id=user.id, kind="navidrome", name="home", base_url="http://nd", secret="x")
        db.session.add(server)
        db.session.flush()
        db.session.add(ServerTrack(server_id=server.id, remote_id=str(uuid.uuid4()), title=title,
                                   artist=artist_name, song_id=song.id, file_path=file_path, duration=200))
    db.session.flush()
    return song


def playlist_with(user, songs, name="Road trip"):
    pl = Playlist(name=name, user_id=user.id)
    db.session.add(pl)
    db.session.flush()
    for song in songs:
        db.session.add(PlaylistSong(playlist_id=pl.id, song_id=song.id))
    db.session.commit()
    return pl


def test_m3u_contains_owned_songs_and_counts_the_rest(client, app, make_user, auth):
    user = make_user("ola")
    owned = owned_song(user, "Teardrop", "Massive Attack", file_path="/music/Massive Attack/Teardrop.flac")
    missing = owned_song(user, "Nude", "Radiohead", file_path=None)  # on no server
    pl = playlist_with(user, [owned, missing])

    res = client.get(f"/api/v1/playlists/{pl.id}/export.m3u", headers=auth(user))
    assert res.status_code == 200
    assert res.mimetype == "audio/x-mpegurl"
    assert res.headers["X-Exported"] == "1"
    assert res.headers["X-Skipped"] == "1"
    assert res.headers["Content-Disposition"] == 'attachment; filename="Road trip.m3u"'
    body = res.get_data(as_text=True)
    assert body.startswith("#EXTM3U\n")
    assert "#EXTINF:200,Massive Attack - Teardrop" in body
    assert "/music/Massive Attack/Teardrop.flac" in body
    assert "Nude" not in body


def test_m3u_rewrites_paths_for_another_device(client, app, make_user, auth):
    user = make_user("pim")
    song = owned_song(user, "Dummy", "Portishead", file_path="/music/Portishead/Dummy/01.mp3")
    pl = playlist_with(user, [song])

    res = client.get(
        f"/api/v1/playlists/{pl.id}/export.m3u?from=/music/&to=/storage/emulated/0/Music/",
        headers=auth(user),
    )
    assert "/storage/emulated/0/Music/Portishead/Dummy/01.mp3" in res.get_data(as_text=True)


def test_only_the_owner_can_export(client, app, make_user, auth):
    owner = make_user("quin")
    other = make_user("ros")
    song = owned_song(owner, "Dummy", "Portishead")
    pl = playlist_with(owner, [song])
    pl.is_public = True  # even a public playlist does not export file paths to others
    db.session.commit()

    assert client.get(f"/api/v1/playlists/{pl.id}/export.m3u", headers=auth(other)).status_code == 404
    assert client.get(f"/api/v1/playlists/{pl.id}/export.m3u").status_code == 401


def test_plex_and_subsonic_clients_keep_the_file_path():
    plex = PlexClient.to_track({
        "ratingKey": 7, "title": "Teardrop", "grandparentTitle": "Massive Attack",
        "Media": [{"Part": [{"key": "/library/parts/9/file.flac", "file": "/data/music/teardrop.flac"}]}],
    })
    assert plex.file_path == "/data/music/teardrop.flac"

    sub = SubsonicClient.to_track({"id": "a1", "title": "Nude", "artist": "Radiohead", "path": "Radiohead/Nude.mp3"})
    assert sub.file_path == "Radiohead/Nude.mp3"
