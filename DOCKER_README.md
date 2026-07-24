# SUPRABOT - Docker Deployment Guide

## Quick Start

### 1. Prerequisites
- Docker & Docker Compose installed
- AWS Bedrock API Key (Bearer Token)

### 2. Setup Environment Variables

Create a `.env` file from the example:
```bash
cp .env.example .env
```

Edit `.env` and add your AWS Bedrock credentials:
```env
AWS_BEARER_TOKEN_BEDROCK=your_actual_bedrock_token_here
BEDROCK_REGION=us-west-2
SECRET_KEY=your-secure-secret-key-here
```

### 3. Build and Run

**Option A: Build locally and run**
```bash
docker-compose up --build
```

**Option B: Just run (if image already exists)**
```bash
docker-compose up
```

**Option C: Run in detached mode (background)**
```bash
docker-compose up -d
```

### 4. Access the Application

Open browser and navigate to:
```
http://localhost:5000
```

### 5. Monitor Logs

```bash
# View logs in real-time
docker-compose logs -f

# View specific service logs
docker-compose logs -f suprabot

# View last 100 lines
docker-compose logs --tail=100 suprabot
```

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `AWS_BEARER_TOKEN_BEDROCK` | *(required)* | AWS Bedrock API authentication token |
| `BEDROCK_REGION` | `us-west-2` | AWS region for Bedrock service |
| `MAIN_MODEL_ID` | `us.anthropic.claude-sonnet-4-5-20250929-v1:0` | Claude Sonnet model for reasoning |
| `VISION_MODEL_ID` | `us.anthropic.claude-sonnet-4-5-20250929-v1:0` | Claude model for vision/document analysis |
| `STORAGE_PATH` | `/app/storage` | Path to store documents and indexes |
| `SECRET_KEY` | *(auto-generated)* | Flask session encryption key |

### Getting AWS Bedrock API Key

1. Go to [AWS Console](https://console.aws.amazon.com/)
2. Navigate to **Amazon Bedrock**
3. Go to **API Keys** section
4. Create a new API key or copy existing Bearer Token
5. Add to `.env` file as `AWS_BEARER_TOKEN_BEDROCK`

## Volumes & Persistent Storage

The Docker setup uses two named volumes:

- **`suprabot_storage`**: Stores uploaded documents and generated diagrams
  - Location: `/app/storage` inside container
  - Maps to: `~/suprabot_storage` on host (Docker-managed)

- **`suprabot_cache`**: Caches FAISS indexes for fast restarts
  - Location: `/app/storage/faiss_index` inside container
  - Maps to: `~/suprabot_cache` on host (Docker-managed)

### Access Stored Files

```bash
# On Docker Desktop/Linux, volumes are usually in:
# Linux: /var/lib/docker/volumes/
# Mac: ~/Library/Containers/com.docker.docker/Data/vms/0/

# List volumes
docker volume ls

# Inspect a volume
docker volume inspect suprabot_storage

# Copy files from volume to host
docker cp suprabot-app:/app/storage ./local_storage
```

## Common Tasks

### Stop the Application
```bash
docker-compose down
```

### Stop and Remove Volumes (Clean slate)
```bash
docker-compose down -v
```

### Rebuild Image (after code changes)
```bash
docker-compose up --build
```

### Run Commands Inside Container
```bash
# Enter the container shell
docker-compose exec suprabot bash

# Run Python script
docker-compose exec suprabot python -c "print('Hello')"
```

### View Resource Usage
```bash
docker stats suprabot-app
```

### Check Container Status
```bash
docker ps
docker ps -a  # Include stopped containers
```

## Troubleshooting

### Issue: "Connection refused" when accessing localhost:5000
**Solution**: Wait 30 seconds for the app to fully start (includes index building)
```bash
docker-compose logs -f suprabot
```
Look for "Ready" message in logs.

### Issue: Bedrock API Key Error (400)
**Solution**: Verify your Bearer Token is correct
```bash
# Check your .env file
cat .env | grep AWS_BEARER_TOKEN

# Restart with correct token
docker-compose restart
```

### Issue: Out of Memory
**Solution**: Increase resource limits in `docker-compose.yml`
```yaml
deploy:
  resources:
    limits:
      memory: 8G  # Increase from 4G
```

### Issue: Documents Not Persisting
**Solution**: Check volume mounting
```bash
# Verify volumes exist
docker volume ls | grep suprabot

# Check volume mount in running container
docker inspect suprabot-app | grep Mounts -A 10
```

### Issue: Slow Indexing
**Solution**: This is normal for first run (vision + embedding). Subsequent restarts use cache.
- First run: 2-10 minutes (depending on document size)
- Subsequent runs: 5-30 seconds

## Production Deployment

### Using Docker Swarm
```bash
docker swarm init
docker stack deploy -c docker-compose.yml suprabot
```

### Using Kubernetes

Create `deployment.yaml`:
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: suprabot
spec:
  replicas: 1
  selector:
    matchLabels:
      app: suprabot
  template:
    metadata:
      labels:
        app: suprabot
    spec:
      containers:
      - name: suprabot
        image: suprabot:latest
        ports:
        - containerPort: 5000
        env:
        - name: AWS_BEARER_TOKEN_BEDROCK
          valueFrom:
            secretKeyRef:
              name: bedrock-secret
              key: token
        resources:
          requests:
            memory: "2Gi"
            cpu: "1"
          limits:
            memory: "4Gi"
            cpu: "2"
```

Deploy:
```bash
kubectl apply -f deployment.yaml
```

### Environment-Specific Configs

Create separate `.env` files:
- `.env.dev` - Development settings
- `.env.staging` - Staging settings
- `.env.prod` - Production settings (high security!)

Run with specific config:
```bash
docker-compose --env-file .env.prod up
```

## Security Best Practices

1. **Never commit `.env` to git** — Use `.env.example` only
2. **Rotate API keys regularly** — Update `AWS_BEARER_TOKEN_BEDROCK`
3. **Use strong `SECRET_KEY`** — Generate with: `python -c "import secrets; print(secrets.token_urlsafe(32))"`
4. **Run as non-root** — (Already configured in Dockerfile)
5. **Use secrets management** — For production: AWS Secrets Manager, HashiCorp Vault
6. **Enable HTTPS** — Use nginx reverse proxy with SSL
7. **Restrict network access** — Use firewall rules

## Performance Tuning

### Resource Allocation
```yaml
# For high-load deployments
deploy:
  resources:
    limits:
      cpus: '4'
      memory: 8G
    reservations:
      cpus: '2'
      memory: 4G
```

### Document Indexing Speed
- Split large PDFs into smaller files (< 100MB)
- Parallel uploads use multiple containers (Docker Swarm/K8s)
- FAISS cache dramatically speeds up restarts

## Support & Debugging

Enable debug mode in `docker-compose.yml`:
```yaml
environment:
  DEBUG: 'true'
  FLASK_ENV: development
```

Collect debug info:
```bash
docker-compose logs > debug.log
docker inspect suprabot-app >> debug.log
docker ps -a >> debug.log
```
