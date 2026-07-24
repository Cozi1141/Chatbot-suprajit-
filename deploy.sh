#!/bin/bash

# SUPRABOT Docker Deployment Script
# Usage: ./deploy.sh [--build] [--prod] [--down]

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Parse arguments
BUILD=false
PROD=false
DOWN=false
DETACHED=false

while [[ $# -gt 0 ]]; do
    case $1 in
        --build)
            BUILD=true
            shift
            ;;
        --prod)
            PROD=true
            shift
            ;;
        --down)
            DOWN=true
            shift
            ;;
        -d|--detached)
            DETACHED=true
            shift
            ;;
        -h|--help)
            echo "Usage: ./deploy.sh [OPTIONS]"
            echo ""
            echo "OPTIONS:"
            echo "  --build        Build Docker image before running"
            echo "  --prod         Use production environment (.env.prod)"
            echo "  --down         Stop and remove containers"
            echo "  -d, --detached Run in background"
            echo "  -h, --help     Show this help message"
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            exit 1
            ;;
    esac
done

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}   SUPRABOT Docker Deployment${NC}"
echo -e "${BLUE}========================================${NC}"

# Check if Docker is installed
if ! command -v docker &> /dev/null; then
    echo -e "${RED}❌ Docker is not installed. Please install Docker first.${NC}"
    exit 1
fi

if ! command -v docker-compose &> /dev/null; then
    echo -e "${RED}❌ Docker Compose is not installed. Please install Docker Compose.${NC}"
    exit 1
fi

# Handle down command
if [ "$DOWN" = true ]; then
    echo -e "${YELLOW}Stopping containers...${NC}"
    docker-compose down
    echo -e "${GREEN}✓ Containers stopped${NC}"
    exit 0
fi

# Check for .env file
if [ ! -f ".env" ]; then
    echo -e "${YELLOW}⚠ .env file not found${NC}"

    if [ ! -f ".env.example" ]; then
        echo -e "${RED}❌ .env.example not found either!${NC}"
        exit 1
    fi

    echo "Creating .env from .env.example..."
    cp .env.example .env
    echo -e "${YELLOW}⚠ Please edit .env and add your AWS_BEARER_TOKEN_BEDROCK${NC}"
    exit 1
fi

# Validate .env
if ! grep -q "AWS_BEARER_TOKEN_BEDROCK" .env || grep -q "AWS_BEARER_TOKEN_BEDROCK=your_" .env; then
    echo -e "${RED}❌ AWS_BEARER_TOKEN_BEDROCK not configured in .env${NC}"
    echo "Edit .env and add your Bedrock API key"
    exit 1
fi

# Select environment file
if [ "$PROD" = true ]; then
    ENV_FILE=".env.prod"
    if [ ! -f "$ENV_FILE" ]; then
        echo -e "${YELLOW}Production env file not found, using .env${NC}"
        ENV_FILE=".env"
    fi
    echo -e "${BLUE}Using production environment${NC}"
else
    ENV_FILE=".env"
    echo -e "${BLUE}Using development environment${NC}"
fi

# Build if requested
if [ "$BUILD" = true ]; then
    echo -e "${BLUE}Building Docker image...${NC}"
    docker-compose build --no-cache
    echo -e "${GREEN}✓ Build complete${NC}"
fi

# Prepare docker-compose command
COMPOSE_CMD="docker-compose --env-file $ENV_FILE"

if [ "$DETACHED" = true ]; then
    echo -e "${BLUE}Starting SUPRABOT in background...${NC}"
    $COMPOSE_CMD up -d
    echo -e "${GREEN}✓ SUPRABOT started${NC}"
    echo ""
    echo -e "${BLUE}Container is running in background${NC}"
    echo "View logs: docker-compose logs -f"
    echo "Stop: docker-compose down"
else
    echo -e "${BLUE}Starting SUPRABOT...${NC}"
    echo "Press Ctrl+C to stop"
    echo ""
    $COMPOSE_CMD up
fi

echo -e "${GREEN}✓ Done${NC}"
