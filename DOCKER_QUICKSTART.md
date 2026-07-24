# Quick Start: Run SUPRABOT with Docker

## 30-Second Setup

### 1. Create `.env` file
```bash
cp .env.example .env
```

### 2. Add your AWS Bedrock API Key
Edit `.env` and replace:
```
AWS_BEARER_TOKEN_BEDROCK=your_actual_token_here
```

### 3. Start the app
```bash
docker-compose up --build
```

### 4. Open browser
```
http://localhost:5000
```

---

## Using the Deploy Script

### Make it executable (first time only)
```bash
chmod +x deploy.sh
```

### Start with automatic setup
```bash
./deploy.sh --build
```

### Start in background
```bash
./deploy.sh --detached
```

### Stop all containers
```bash
./deploy.sh --down
```

### View logs
```bash
docker-compose logs -f
```

---

## Environment Variables Explained

| Variable | What is it? | Where to get? |
|----------|-----------|---------------|
| `AWS_BEARER_TOKEN_BEDROCK` | API authentication key | AWS Console → Bedrock → API Keys |
| `BEDROCK_REGION` | AWS region | Usually `us-west-2` or `us-east-1` |
| `SECRET_KEY` | Flask session encryption | Auto-generated, change for production |

---

## Common Issues

**"Connection refused"?** → Wait 30 seconds for indexing to complete

**"API Key error"?** → Double-check your token in `.env`

**"Out of memory"?** → Increase limits in `docker-compose.yml` (see DOCKER_README.md)

---

## Full Documentation

See `DOCKER_README.md` for:
- Production deployment
- Kubernetes setup
- Performance tuning
- Troubleshooting
- Security best practices












● Based on the project structure, here are the commands to run this application:

  Option 1: Docker (Recommended)

  # Quick start
  docker-compose up --build

  # Or with deployment script
  chmod +x deploy.sh
  ./deploy.sh --build

  # Start in background
  ./deploy.sh --detached

  # Stop containers
  ./deploy.sh --down

  Access: http://localhost:5000

  ---
  Option 2: Local Python (Flask Web App)

  # 1. Install dependencies
  pip install -r requirements.txt

  # 2. Create .env file with your AWS Bedrock credentials
  cp .env.example .env
  # Edit .env and add: AWS_BEARER_TOKEN_BEDROCK=your_actual_token

  # 3. Run the Flask app
  python app/routes.py
  # or
  python -m flask run

  Access: http://localhost:5000

