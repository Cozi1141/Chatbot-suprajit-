# SUPRABOT Deployment & Docker Guide

## 📦 Files Created

```
Chatbot-suprajit-/
├── Dockerfile                 # Container definition (uses Python 3.11-slim)
├── docker-compose.yml         # Orchestration (with volumes, env, health check)
├── deploy.sh                  # Easy deployment script
├── .dockerignore              # Files to exclude from Docker build
├── .env.example               # Template for environment variables
│
├── DOCKER_QUICKSTART.md       # ⭐ Start here - 30-second setup
├── DOCKER_README.md           # Full documentation & troubleshooting
└── DEPLOYMENT_GUIDE.md        # This file
```

---

## 🚀 Start Here: QUICKSTART

### For Development

```bash
# 1. Copy environment template
cp .env.example .env

# 2. Edit and add your AWS Bedrock token
nano .env  # or use your editor

# 3. Run with Docker
docker-compose up --build
```

### For Production

```bash
# 1. Create production env file
cp .env.example .env.prod

# 2. Add secure API key and change SECRET_KEY
nano .env.prod

# 3. Deploy with production settings
./deploy.sh --prod --build
```

---

## 🔑 AWS Bedrock Setup

### Get Your API Key

1. Go to [AWS Console](https://console.aws.amazon.com/)
2. Search for **"Bedrock"**
3. Click **Amazon Bedrock** → **API Keys** (sidebar)
4. Create new key or copy existing
5. Copy the Bearer Token
6. Paste into `.env`:
   ```
   AWS_BEARER_TOKEN_BEDROCK=paste_token_here
   ```

### Verify It Works

```bash
# Check if container can reach Bedrock
docker-compose exec suprabot curl -H "Authorization: Bearer $AWS_BEARER_TOKEN_BEDROCK" \
  https://bedrock-runtime.us-west-2.amazonaws.com/model/us.anthropic.claude-sonnet-4-5-20250929-v1%3A0/converse
```

---

## 📋 Docker Compose Overview

### What It Does

| Component | Purpose |
|-----------|---------|
| **Image** | Builds from Dockerfile (Python 3.11 + dependencies) |
| **Port 5000** | Maps container:5000 → localhost:5000 |
| **Volumes** | Persist documents & FAISS index across restarts |
| **Health Check** | Auto-restarts if app becomes unresponsive |
| **Resource Limits** | CPU: 1-2 cores, RAM: 2-4 GB |

### Volumes

```
suprabot_storage/       → Uploaded documents & generated diagrams
                        Location: /app/storage inside container
                        Persists across container restarts

suprabot_cache/         → FAISS index & vision descriptions
                        Location: /app/storage/faiss_index
                        Makes restarts 100x faster!
```

---

## 🛠️ Common Commands

```bash
# Start
docker-compose up

# Start in background
docker-compose up -d

# Stop
docker-compose down

# View logs (real-time)
docker-compose logs -f suprabot

# Rebuild after code changes
docker-compose up --build

# Execute command in container
docker-compose exec suprabot python -c "..."

# Check resource usage
docker stats suprabot-app

# Clean everything (including volumes!)
docker-compose down -v
```

---

## 📊 Environment Variables

Create `.env` with these variables:

```bash
# ✅ Required: Your AWS API Key
AWS_BEARER_TOKEN_BEDROCK=your_token_here

# Optional: AWS Region (default: us-west-2)
BEDROCK_REGION=us-west-2

# Optional: Model IDs (default: Claude Sonnet 4.5)
MAIN_MODEL_ID=us.anthropic.claude-sonnet-4-5-20250929-v1:0
VISION_MODEL_ID=us.anthropic.claude-sonnet-4-5-20250929-v1:0

# Optional: Storage path (default: /app/storage)
STORAGE_PATH=/app/storage

# Optional: Flask secret (should be random in production)
SECRET_KEY=change-me-in-production
```

---

## 🐳 Dockerfile Details

```dockerfile
FROM python:3.11-slim

# Installs:
# - graphviz       (for diagram generation)
# - libopenblas    (for numerical computations)
# - gfortran       (for scientific libraries)

# Exposes port 5000
# Includes health check every 30 seconds
# Runs: python run.py
```

---

## 🔒 Security Checklist

- [ ] Never commit `.env` to git (use `.env.example`)
- [ ] Use strong `SECRET_KEY` (run: `python -c "import secrets; print(secrets.token_urlsafe(32))"`)
- [ ] Rotate AWS API keys every 90 days
- [ ] For production: Use secrets manager (AWS Secrets Manager, HashiCorp Vault)
- [ ] For production: Enable HTTPS (use nginx reverse proxy)
- [ ] For production: Restrict network access with firewall

---

## 🚨 Troubleshooting

### Issue: Connection refused
```
Wait 30+ seconds for FAISS indexing to complete
docker-compose logs -f  # watch the logs
```

### Issue: API Key not working
```
# Verify token in .env
cat .env | grep AWS_BEARER

# Check container received it
docker-compose exec suprabot env | grep AWS_BEARER
```

### Issue: Slow startup
```
# First run builds FAISS index (normal: 2-10 min)
# Subsequent runs use cache (normal: 5-30 sec)
# Check logs to verify caching works:
docker-compose logs | grep "Loading cached"
```

### Issue: Out of memory
```yaml
# Edit docker-compose.yml:
deploy:
  resources:
    limits:
      memory: 8G  # Increase from 4G
```

---

## 📈 Performance Tips

1. **First Startup**: Slow (2-10 min) due to PDF indexing
2. **Cached Restarts**: Fast (5-30 sec) thanks to FAISS cache
3. **Large PDFs**: Split into < 100MB files for faster processing
4. **Parallel Uploads**: Use Docker Swarm/Kubernetes for multiple containers

---

## 🌐 Production Deployment

### Option 1: Docker Swarm
```bash
docker swarm init
docker stack deploy -c docker-compose.yml suprabot
```

### Option 2: Kubernetes
```bash
kubectl apply -f k8s-deployment.yaml
```

### Option 3: Cloud Platforms

**AWS ECS:**
```bash
aws ecs register-task-definition --cli-input-json file://task-def.json
```

**Google Cloud Run:**
```bash
gcloud run deploy suprabot --source .
```

**Azure Container Instances:**
```bash
az container create --resource-group mygroup \
  --name suprabot \
  --image suprabot:latest
```

---

## 📚 Full Documentation

See detailed guides:
- `DOCKER_QUICKSTART.md` - 30-second setup
- `DOCKER_README.md` - Complete reference

---

## ❓ Getting Help

```bash
# View all options
./deploy.sh --help

# Check logs
docker-compose logs -f

# Inspect container
docker inspect suprabot-app

# Test connection
docker-compose exec suprabot curl http://localhost:5000/api/status
```

---

## ✅ Next Steps

1. Copy `.env.example` to `.env`
2. Add your AWS Bedrock API key
3. Run: `docker-compose up --build`
4. Open: http://localhost:5000
5. Upload documents and start chatting!
