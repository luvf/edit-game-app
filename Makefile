
NGINX_PREFIX := $(CURDIR)/nginx
NGINX_CONF := .nginx/nginx.conf
# Relatif au prefixe, comme dans nginx.conf : c'est la que nginx ecrit son PID.
NGINX_PID := $(NGINX_PREFIX)/tmp/nginx/nginx.pid

.PHONY: nginx-start nginx-stop nginx-reload nginx-status runserver dev


########################################################################################################################
# Project installation
########################################################################################################################

install:
	pyenv virtualenv --force 3.12.3 edit-game
	pyenv local edit-game
install-angular:
	npm install -g @angular/cli

########################################################################################################################
# Quality checksma
########################################################################################################################


SOURCES := jugger_video_manipulation api core game_autoedit

# Every kind of job once, in the Docker images (see DEPLOYMENT.md).
smoke:
	docker/smoke.sh

smoke-cpu:
	docker/smoke.sh cpu

test:
	uv run pytest tests --cov core --cov api --cov jugger_video_manipulation --cov game_autoedit --cov-report term --cov-report=html --cov-report xml --junit-xml=tests-results.xml

########################################################################################################################
# Translations of the backend messages (English in the code, French and German in locale/<lang>/LC_MESSAGES/django.po)
########################################################################################################################

# Les dossiers lus pour les messages : ce que l'app web montre. game_autoedit (outil en terminal) reste en anglais.
MESSAGES_IGNORE := --ignore='frontend/*' --ignore='node_modules/*' --ignore='game_autoedit/*' --ignore='tmp/*' \
	--ignore='experiments/*' --ignore='.venv/*' --ignore='tests/*' --ignore='htmlcov/*' --ignore='medias/*' \
	--ignore='videos/*' --ignore='output/*' --ignore='static/*' --ignore='json_files/*' --ignore='logs/*'

# Met a jour les .po avec les messages du code : les nouveaux arrivent avec un msgstr vide, a traduire.
messages:
	uv run python manage.py makemessages -l fr -l de --no-wrap $(MESSAGES_IGNORE)

# Compile les .po en .mo, ce que Django lit : a lancer apres chaque correction d'un .po.
compilemessages:
	uv run python manage.py compilemessages -l fr -l de --ignore='.venv'

# Echoue si un message n'est pas traduit, ou marque fuzzy, dans un .po.
messages-check:
	@for po in locale/*/LC_MESSAGES/django.po; do \
		printf "%s: " $$po; LC_ALL=C msgfmt --check --statistics -o /dev/null $$po 2>&1; \
		LC_ALL=C msgfmt --statistics -o /dev/null $$po 2>&1 | grep -qE 'untranslated|fuzzy' && exit 1; \
	done; true

format-check:
	uv run ruff format --check $(SOURCES)

format-fix:
	uv run ruff format $(SOURCES)

lint-check:
	uv run ruff check $(SOURCES)

lint-fix:
	uv run ruff check $(SOURCES) --fix

type-check:
	uv run mypy api core game_autoedit jugger_video_manipulation



########################################################################################################################
# Auto-edit (génération de cuts par ML)
########################################################################################################################

# Encode d'avance, pour le run en production, les games jamais encodées : leur
# première proposition prend alors quelques secondes au lieu de minutes.
#   make autoedit-prepare ARGS="--tournament 'XII TNZ'"
autoedit-prepare:
	nice -n 10 $(RUN) python manage.py autoedit_prepare $(ARGS)

# Archives restées au-dessus de 1080p parce que la sonde ffprobe échouait.
# Aperçu par défaut ; --apply enfile réellement les rendus.
archives-oversized:
	$(RUN) python manage.py rerender_oversized_archives

archives-oversized-apply:
	$(RUN) python manage.py rerender_oversized_archives --apply

# L'entraînement du modèle a ses propres cibles, dans un fichier que tous les dépôts n'ont pas.
-include training.mk


########################################################################################################################
# Deployment
########################################################################################################################

# direnv charge .envrc (DJANGO_SECRET_KEY, CHANNEL_ID, ...). Les runners d'IDE
# (config Makefile PyCharm, etc.) ne passent pas par le shell, donc pas par le
# hook direnv : on l'appelle explicitement quand il est disponible.
DIRENV := $(shell command -v direnv 2>/dev/null)
ifdef DIRENV
RUN := direnv exec . uv run
else
RUN := uv run
endif

start-server:
	$(RUN) python manage.py runserver


nginx-start:
	@if [ -f "$(NGINX_PID)" ] && kill -0 "$$(cat $(NGINX_PID))" 2>/dev/null; then \
		echo "Nginx est déjà lancé avec le PID $$(cat $(NGINX_PID))"; \
	else \
		echo "Démarrage de Nginx sur http://localhost:8081"; \
		mkdir -p "$(NGINX_PREFIX)/logs" "$(NGINX_PREFIX)/tmp/nginx"; \
		nginx -p "$(NGINX_PREFIX)" -c "$(NGINX_CONF)"; \
	fi

nginx-stop:
	@if [ -f "$(NGINX_PID)" ]; then \
		echo "Arrêt de Nginx avec le PID $$(cat $(NGINX_PID))"; \
		nginx -p "$(NGINX_PREFIX)" -c "$(NGINX_CONF)" -s quit || true; \
		rm -f "$(NGINX_PID)"; \
	else \
		echo "Aucun PID Nginx trouvé"; \
	fi

nginx-reload:
	@if [ -f "$(NGINX_PID)" ] && kill -0 "$$(cat $(NGINX_PID))" 2>/dev/null; then \
		echo "Reload de Nginx"; \
		nginx -p "$(NGINX_PREFIX)" -c "$(NGINX_CONF)" -s reload; \
	else \
		echo "Nginx n'est pas lancé"; \
	fi

nginx-status:
	@if [ -f "$(NGINX_PID)" ] && kill -0 "$$(cat $(NGINX_PID))" 2>/dev/null; then \
		echo "Nginx est lancé avec le PID $$(cat $(NGINX_PID))"; \
	else \
		echo "Nginx n'est pas lancé"; \
	fi


dev: nginx-start
	python manage.py runserver