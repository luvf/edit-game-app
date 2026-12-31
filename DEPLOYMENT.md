# Deploying edit-game

The application runs in one container on any machine with Docker and an NVIDIA graphics card, with everything that
lasts kept outside the image. Accounts, rights per action and the YouTube sign-in from the browser are in (see
[Accounts](#accounts)). Read [Before opening it to the Internet](#before-opening-it-to-the-internet) before you open it.

**Starting from a release, with no source code?** Read [Installing a release](#installing-a-release), then
[What you provide](#what-you-provide).

## The parts

| Service | What it does                                                                                              | GPU |
|---------|-----------------------------------------------------------------------------------------------------------|-----|
| `app`   | The whole application in **one** container and one image (`docker/all.sh`): Django and its API (gunicorn), the workers by lane (`gpu`: ML cuts and SD card analysis; `encode`: renders, proxies, archives; `upload`: YouTube), the scheduler, and Caddy (HTTPS, the front, the static files, the videos). Applies the migrations when it starts. | yes |
| `db`    | Optional (`--profile with-db`): a database next to it. Otherwise `DATABASE_URL` points at yours.          |     |

The image is the last stage of the `Dockerfile`: the backend, the weights of the encoders, the front and Caddy. The
storage is a set of folders shared with the container (no object storage): ffmpeg and the model read and write plain
files.

```
 browser ──HTTPS──► app ┬─ Caddy ──/api/──► gunicorn ──► db (PostgreSQL, yours or --profile with-db)
                        │    └─ the front, /static/, /medias/, /tournois/ (exact addresses)
                        └─ workers, scheduler ──► storage (shared folders)
```

## Requirements

- Docker with Compose v2, and the
  [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/) for the GPU.
- An NVIDIA card with NVENC; 8 GB of memory is enough for one GPU job at a time.
- Disk: the tournaments take terabytes (rushes, archives); the auto-edit models about 3 GB.
- A domain name pointing at the machine, ports 80 and 443 open, for Caddy's certificate.

## One container

`docker-compose.yml` runs the whole backend in one container (`docker/all.sh`: the API, the workers and the
scheduler). The database is **not** in it: `DATABASE_URL` in `.env` says where it is, any PostgreSQL
(`postgres://user:password@host:5432/name`). `--profile with-db` adds one next to it.

```bash
docker compose up -d --build
```

The workers inside are named by `WORKERS`, `lane:slots` separated by commas (default `gpu:1,encode:1,upload:1`). With
`WORKERS=all:1` a single worker takes every job, one at a time: nothing computes on the card at the same time as an
encode. The container stops when one of its processes does, for `restart: unless-stopped` to start it again.

Caddy is in the container: it gets the HTTPS certificate of `SITE_ADDRESS` (its state is in the `caddy-data` volume),
serves the front, the static files and the videos, and passes `/api/`, `/admin/` and `/api-auth/` to gunicorn
(`docker/Caddyfile` lists which paths go where). With a web server of your own, set `PROXY=0`: Caddy stays out and the
API is on port 8000 (`BACKEND_BIND`, `127.0.0.1` by default).

## First start

```bash
cp .env.example .env          # then fill it: domain, secrets, storage folders
docker compose up -d --build
docker compose run --rm app manage createsuperuser
```

Every image carries the weights of the encoders (DINOv2, EAT, Whisper turbo; about 2.3 GB, licences in
`THIRD_PARTY_NOTICES.md`): nothing is downloaded when it starts. Only the clients' image also carries the models: the
auto-edit run (`AUTOEDIT_RUN` names the one in use) and the game splitter (see [The two images](#the-two-images)). At each start `docker/seed.sh` copies the run and the splitter into the `autoedit-cache`
volume (`/data/autoedit-cache`) **if it lacks them**; a run already there is never overwritten. A new run shipped with
an image is added beside the others: `AUTOEDIT_RUN` picks the one in use. Another
run may need other encoders: add them to `docker/fetch_models.py`.

What is left to put in place:

1. **The teams' logos**, the YouTube client and the rest of [What you provide](#what-you-provide).

## Configuration

Every variable is described in [.env.example](.env.example). Each one left unset keeps the development machine's
value, which is why `runserver` needs none. In the images, the paths point under `/data` (see the `Dockerfile`).

Stored paths: the database keeps absolute paths of the files (the videos' files). A
database copied from another machine must see its files at the same paths, or have them rewritten: starting from an
empty database avoids it.

## Workers

A worker takes the queued jobs of its kinds, up to `--slots` at once. Any number of workers may run, on this machine
or others, as long as they reach the database and the storage at the same paths.

| Kind           | Lane            | Job                                                |
|----------------|-----------------|----------------------------------------------------|
| `ml_cut`       | `gpu`           | A cut proposed by the model.                       |
| `analysis`     | `gpu`           | The games found in an SD card's takes, previews.   |
| `cut_render`   | `encode`        | A cut rendered.                                    |
| `game_proxy`   | `encode`        | The light copy of a game.                          |
| `game_archive` | `encode`        | The archive of a game (AV1).                       |
| `gen_cut`      | `encode`        | A cut read back from an edited video.              |
| `upload`       | `upload`        | A render sent to YouTube (private or unlisted).    |

`--kinds` takes kinds or lanes (`all`, `gpu`, `encode`, `upload`), comma separated. Within a worker, the SD card previews
come first (someone waits on them), then jobs by priority and age; the analysis of a take ranks as an ML cut.

Each worker touches its row in the database every 10 s. A job whose worker has been silent for 60 s goes back in the
queue, picked up by another worker; its process is stopped when it was on the same machine. Machines must keep their
clocks in sync (NTP). Stopping a worker (`docker compose stop`, an update) puts its jobs back in the queue: they start
over from the beginning when a worker is back.

Running more than one job at once is possible but untested so far: the time estimates of the render queue page still
assume one job after the other, and two jobs of one game at once (an archive and its ML cut) are not ruled out.

## Updates

The images hold no data: the database is in the `pgdata` volume, the files in the storage folders and the other
volumes. An update replaces the images and keeps all of them.

```bash
git pull
docker compose up -d --build   # from the sources; from a release, see "Installing a release"
```

`app` applies the new migrations when it starts, before its workers take jobs. Jobs under way are put
back in the queue and start over.

Back up the database before an update:

```bash
docker compose exec db pg_dump -U editgame editgame | gzip > editgame-$(date +%F).sql.gz
```

## The two images

| Image | Models | Who may pull it |
|---|---|---|
| `ghcr.io/<owner>/edit-game-app:X.Y.Z` | none: no cut proposed, no game found on an SD card | whom its owner lets |
| `ghcr.io/<owner>/edit-game-client:X.Y.Z` | the auto-edit run and the splitter | the clients, by name |

They are installed the same way. With `edit-game-app` and models of your own, mount their folder (`runs/<name>/`,
`splitter/`) on the image's: `- ./models:/opt/autoedit-seed:ro` under the `volumes` of `app`.

## Installing a release

A release is a tag `vX.Y.Z` on a commit whose CI is green. The workflow `.github/workflows/release.yml` builds
`edit-game-app`, runs the smoke test on it, then publishes that very image. The GitHub release gets `docker-compose.yml`, `env.example` (the `.env.example` of the sources, without the dot GitHub
would drop) and this file.

```bash
git tag v0.1.0 && git push origin v0.1.0        # who publishes
```

Who deploys needs no source code, only the image and those files:

1. For an image that is not public: the owner gives your GitHub account the right to read it, and you make yourself a
   classic **token** with the single permission `read:packages`.
   `echo <token> | docker login ghcr.io -u <github user> --password-stdin`
2. `docker-compose.yml` and `env.example` of the release; `cp env.example .env`, fill it, and set
   `IMAGE=ghcr.io/<owner>/edit-game-client:X.Y.Z` (or `edit-game-app`).
3. `docker compose pull && docker compose up -d` (no `--build`: there is nothing to build from).

To update: change the tag in `IMAGE`, `docker compose pull && docker compose up -d`. To go back: put the old tag.

The clients' image is **restricted**: only the accounts its owner named can pull it. It does not hide the models from
them, though: whoever holds the image can read its files. What protects them is who gets access, and the licence.

## What you provide

The image holds no secret and no data of yours. These are yours to bring:

| What | How |
|---|---|
| `DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD` | Generate them (`.env.example` gives the command). |
| A domain name | Pointing at the machine: Caddy gets the HTTPS certificate by itself. |
| The administrator | `docker compose run --rm app manage createsuperuser`, then the other accounts from the admin. |
| The storage folders | `STORAGE_DIR`, with the tournaments (`tournois/<tournament>/rushs/…`): large, terabytes. |
| The teams' logos | In `$STORAGE_DIR/miniatures/team_logos/`, for the thumbnails. |
| **YouTube** (optional) | See below. |

The encoders are in every image, the auto-edit run and the game splitter in the clients': nothing to download or copy.

### YouTube is optional

Without it, everything runs (analysis, ML cuts, montage, archive); only the upload to YouTube is off. To turn it on:

1. **Make your own Google Cloud project**, enable the *YouTube Data API v3*, and create an OAuth client of type
   **Web application**, with `https://<your domain>/api/youtube/oauth/callback/` among its authorized redirect URIs.
   Download it as `client_secret.json` into the `secrets` volume (`/data/secrets`), and set
   `YOUTUBE_OAUTH_REDIRECT_URI` to that address.
2. **Sign each channel in from the front**: *YouTube* page, **Reconnect**. The token stays in your own installation,
   in the `secrets` volume. Keep `YOUTUBE_LOCAL_SIGN_IN=0`: no browser opens on the server.
3. Give each channel to its users in the admin (see [Accounts](#accounts)).

Why a project of your own: the quota (10 000 units and 100 uploads a day) is counted per Google project, and the
consent screen shows its name. Another person's client would spend their quota and carry their name. While the
project is in *testing*, Google ends a token after **7 days**: **Reconnect** renews it; putting the project in
production (which Google may check) ends that.

## Accounts

Everything in the API needs a signed-in user (session cookie). Accounts are made in the Django admin (`/admin/`);
there is no sign-up. The first one is the `createsuperuser` above, who holds every right.

- **Rights**: one per sensitive action (`accounts/rights.py`). Give them through a **role**: the groups `admin`
  and `editor` are made by `migrate` with their starting rights; the admin may change them afterwards (a role
  that exists is never reset). A user without a role may only read.
- **YouTube channels**: in the admin, each channel lists the users who may act on it (`users`). A user sees and updates
  only those channels. A superuser acts on all of them.
- **YouTube quota**: counted per **API key** (`YTApiKey`, one per Google project), whatever the channel or the user.
  The default key uses `CLIENT_SECRET_FILE`; a key with its own `client_secret_file` and a channel pointing at it
  spend on another project's quota. A channel's token is only good for the client that issued it. The count is
  shown in the front, never enforced here.

## Uploading to YouTube

A YouTube render can be sent to a channel from the front: *after the render* (a box next to the preset, which queues
the upload behind the render) or from the thumbnail page (**Upload to YouTube**). The video goes up **private or
unlisted**, never public; once done it is recorded, linked to its metadata, and the thumbnail and description are
updated as usual. It needs the `youtube_upload` right and a channel given to the user.

- An upload counts against the project's **100 uploads a day** (`YTApiKey.daily_uploads`), apart from the 10 000 units.
  The count is by key, as the quota is; an upload past it fails with a message, and may be run again after midnight
  (Pacific time).
- The file goes in 64 MB parts; a failed part is tried again, a failed upload is not resumed: run the job again.
- The `youtube_upload` right is added to the `admin` and `editor` roles by `migrate`.

## Testing a deployment

`docker/smoke.sh` runs every kind of job once in the real images, on a throwaway stack (its own database and
storage, removed at the end), and says what failed. It generates a 90 s rush with ffmpeg, then runs a proxy, an
archive, an ML cut and a cut render through the workers, and checks the files they filed.

```bash
docker/smoke.sh        # the one-container deployment, with the graphics card: NVENC, CUDA decoding, the model
docker/smoke.sh cpu    # without the card: CPU encoders, no model
docker/smoke.sh --keep # leave the stack up to look at it
```

The run and the encoders are those of the image: without a model in it, only `cpu` can pass. In the GPU mode it fails if no encode ran on the card.

The same check on a running deployment: `docker compose exec app python manage.py smoke` (the game it makes is deleted
afterwards).

A graphics card in a container needs the NVIDIA container toolkit and its runtime in Docker
(`nvidia-ctk runtime configure --runtime=docker`, then restart Docker). On Arch, after an update of the NVIDIA
libraries, the container may fail to start on a missing `libnvidia-*` file: the CDI file is stale, regenerate it with
`systemctl start nvidia-cdi-refresh.service`. `docker run --rm --gpus all <image> nvidia-smi -L` tells.

## Before opening it to the Internet

What the image does for you, and what stays yours:

- **Done**: `DJANGO_DEBUG=0` in the image (the debug toolbar is not even installed); the settings refuse an empty
  `DJANGO_SECRET_KEY`; an empty `DJANGO_ALLOWED_HOSTS` lets no host in; no CORS origin is allowed unless listed; the
  cookies are `Secure` with `DJANGO_BEHIND_HTTPS_PROXY=1`; every API call needs a signed-in user holding the right
  for the action; Caddy gets the certificate, redirects HTTP to HTTPS, and adds `nosniff`, `Referrer-Policy` and
  `X-Frame-Options` to what it serves itself. The folders of `/tournois/` are not listed.
- **Yours to set** in `.env`: a real `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD`; `SITE_ADDRESS`,
  `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` to your domain; `DJANGO_BEHIND_HTTPS_PROXY=1`. Keep `.env`
  readable by you only. Port 8000 is bound to `127.0.0.1` (`BACKEND_BIND`): keep it so, Caddy is the way in.
- **HSTS** is off (`DJANGO_HSTS_SECONDS=0`): once a browser has it, it refuses plain HTTP to the site for that long.
  Raise it by steps once HTTPS works. `includeSubdomains` and `preload` are not set on purpose, for the same reason.
- **`manage.py check --deploy`** then reports `SECURE_SSL_REDIRECT` (Caddy does the redirect: Django sees only the
  proxy's requests) and, with HSTS on, the two settings above. Those are known and left as they are.
- **Not covered**: nothing slows down guesses at a password on `/admin/` or `/api-auth/`; keep both behind a VPN or
  an allow-list of your own until it does. The container runs as root, so the files it writes to the storage belong
  to root.

## Not ready yet

- **The videos** under `/tournois/` are served to anyone who has their exact address (no listing).
- **Uploads** go through the API, which copies each received file to the storage in a thread. An upload cut
  off by a restart resumes when the scheduler starts.
- **The image is large** (about 10 GB, torch and CUDA included): the price of one container that holds the API and the
  model.
