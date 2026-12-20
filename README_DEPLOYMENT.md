# FLUXA Backend Deployment Guide

## ⚠️ Important: Choose the Right Platform

### Railway (Recommended)
**Best for**: Free tier with no compromises

```bash
npm i -g @railway/cli
railway login
railway init
railway add postgresql redis
railway up
```

**Why Railway:**
- ✅ FFmpeg included
- ✅ Persistent storage (1GB)
- ✅ No cold starts
- ✅ 500 hours/month free

---

### Render (Alternative)
**Best for**: Simplest setup, but with limitations

#### Option 1: Using Dockerfile (Recommended)
1. Push to GitHub
2. On Render: Choose "Docker" runtime
3. Render will use `Dockerfile` (includes ffmpeg)

#### Option 2: Using render.yaml
⚠️ **Limitations:**
- No FFmpeg (video processing may fail)
- Cold starts after 15 min
- Ephemeral storage (files lost on restart)

```bash
# Push to GitHub
gh repo create fluxa-backend --private --source=. --push

# Deploy on Render.com
1. Sign in with GitHub
2. New → Blueprint
3. Connect repository
4. Deploy
```

---

## Environment Variables

All required env vars are set in `render.yaml` or `railway.toml`.

**Required:**
- `DATABASE_URL` - Auto-set by platform
- `REDIS_URL` - Auto-set by platform
- `TOKEN_SECRET` - Auto-generated

**Optional:**
- `YOUTUBE_API_KEY` - For enhanced YouTube metadata
- `VIMEO_ACCESS_TOKEN` - For Vimeo private videos

---

## Post-Deployment

### Test Health Check
```bash
curl https://your-app-name.onrender.com/health
```

### Expected Response
```json
{
  "status": "ok",
  "version": "1.0.0",
  "database": "connected",
  "ffmpeg_available": true,
  "ytdlp_available": true
}
```

### Update Frontend CORS
If `ffmpeg_available: false`, switch to Docker deployment.

---

## Troubleshooting

### "ffmpeg not found"
- **Cause**: Using render.yaml on Render
- **Fix**: Deploy with Dockerfile instead

### "Database connection failed"
- **Cause**: Migrations didn't run
- **Fix**: Check logs, manually run: `alembic upgrade head`

### "Files disappearing"
- **Cause**: Ephemeral storage on free tier
- **Fix**: Upgrade to paid tier with persistent disk

---

## Cost Comparison

| Platform | Free Tier | FFmpeg | Storage | Cold Start |
|----------|-----------|--------|---------|------------|
| **Railway** | 500hrs | ✅ | 1GB | ❌ |
| **Render (Docker)** | 24/7 | ✅ | Ephemeral | ✅ 15min |
| **Render (YAML)** | 24/7 | ❌ | Ephemeral | ✅ 15min |

**Winner**: Railway for free tier, Render for simplicity
