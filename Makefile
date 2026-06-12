DOCKER_COMPOSE = docker compose
COMPOSE = $(DOCKER_COMPOSE)
BUILD_ENV = DOCKER_BUILDKIT=1 COMPOSE_BAKE=true

RESET = \033[0m
BOLD = \033[1m
DIM = \033[2m
GREEN = \033[32m
YELLOW = \033[33m
BLUE = \033[34m
MAGENTA = \033[35m
CYAN = \033[36m

.PHONY: all up down clean fclean reset-local-db reset-local-volumes re build rebuild logs ps shell

# 기본 실행: Docker Compose 서비스를 백그라운드로 올립니다.
all: up

# 서버, PostgreSQL, Mosquitto 컨테이너를 백그라운드로 실행합니다.
up:
	@printf "$(BLUE)$(BOLD)==> Starting containers$(RESET)\n"
	@$(COMPOSE) up -d
	@printf "$(GREEN)$(BOLD)OK$(RESET) Containers are up.\n"

# 실행 중인 Compose 서비스를 내립니다. 볼륨은 삭제하지 않습니다.
down:
	@printf "$(YELLOW)$(BOLD)==> Stopping containers$(RESET)\n"
	@$(COMPOSE) down
	@printf "$(GREEN)$(BOLD)OK$(RESET) Containers are stopped. Volumes preserved.\n"

# 서비스를 내리고 Docker의 안전한 캐시/찌꺼기를 정리합니다. 볼륨은 삭제하지 않습니다.
clean:
	@printf "$(YELLOW)$(BOLD)==> Cleaning Docker cache$(RESET)\n"
	@$(COMPOSE) down
	@docker system prune -f
	@printf "$(GREEN)$(BOLD)OK$(RESET) Containers stopped and Docker cache cleaned. Volumes preserved.\n"

# 서비스를 내리고 로컬 이미지까지 강하게 정리합니다. 볼륨은 삭제하지 않습니다.
fclean:
	@printf "$(MAGENTA)$(BOLD)==> Deep cleaning Docker resources$(RESET)\n"
	@$(COMPOSE) down --remove-orphans --rmi local
	@docker system prune -af
	@printf "$(GREEN)$(BOLD)OK$(RESET) Docker resources cleaned. Volumes preserved.\n"

# Compose 서비스를 내리고 로컬 PostgreSQL 데이터 볼륨만 삭제합니다.
reset-local-db:
	@printf "$(MAGENTA)$(BOLD)==> Removing local PostgreSQL volume$(RESET)\n"
	@$(COMPOSE) down --remove-orphans
	@docker volume rm -f tempio_postgres-data
	@printf "$(GREEN)$(BOLD)OK$(RESET) Local PostgreSQL volume removed.\n"

# Compose 서비스를 내리고 이 프로젝트의 로컬 데이터 볼륨을 모두 삭제합니다.
reset-local-volumes:
	@printf "$(MAGENTA)$(BOLD)==> Removing local Compose volumes$(RESET)\n"
	@$(COMPOSE) down --volumes --remove-orphans
	@printf "$(GREEN)$(BOLD)OK$(RESET) Local Compose volumes removed.\n"

# clean 후 다시 all을 실행해 컨테이너를 새로 올립니다.
re: clean all

# Docker 이미지를 빌드만 하고 컨테이너는 실행하지 않습니다.
build:
	@printf "$(BLUE)$(BOLD)==> Building images$(RESET)\n"
	@$(BUILD_ENV) $(COMPOSE) build
	@printf "$(GREEN)$(BOLD)OK$(RESET) Images are built.\n"

# 이미지를 다시 빌드하고 컨테이너를 백그라운드로 실행합니다.
rebuild:
	@printf "$(BLUE)$(BOLD)==> Rebuilding and starting containers$(RESET)\n"
	@$(BUILD_ENV) $(COMPOSE) up -d --build
	@printf "$(GREEN)$(BOLD)OK$(RESET) Images are rebuilt and containers are up.\n"

# 모든 Compose 서비스 로그를 실시간으로 확인합니다.
logs:
	@printf "$(CYAN)$(BOLD)==> Streaming logs$(RESET) $(DIM)(Ctrl-C to stop)$(RESET)\n"
	@$(COMPOSE) logs -f

# 현재 컨테이너 상태를 확인합니다.
ps:
	@printf "$(CYAN)$(BOLD)==> Container status$(RESET)\n"
	@$(COMPOSE) ps

# server 컨테이너 내부 shell에 접속합니다.
shell:
	@printf "$(CYAN)$(BOLD)==> Opening shell in server container$(RESET)\n"
	@$(COMPOSE) exec server sh
