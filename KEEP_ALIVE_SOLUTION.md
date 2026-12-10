# Keep Render.com Free Tier Awake - 15 Minute Sleep Solution

## Problem
Render.com free tier web dynos go to sleep after 15 minutes of inactivity. When the dyno sleeps, it takes 30-60 seconds to wake up on the next request, causing brief downtime.

## Solution
Set up a keep-alive automation that pinges your Render service every 14 minutes, keeping it awake continuously.

## Implementation Options

### Option 1: OpenCode Automation (Recommended)
Create a scheduled automation that periodically hits your Render URL.

**Automation Configuration:**
```json
{
  "name": "keep_render_awake",
  "trigger": {
    "type": "every",
    "every": "14 minutes",
    "tz": "UTC"
  },
  "action": {
    "type": "shell",
    "command": "curl -s -o /dev/null -w '%{http_code}' https://YOUR-RENDER-NAME.onrender.com/"
  }
}
```

**To create this automation via OpenCode CLI:**
```bash
opencode automation create \
  --name keep_render_awake \
  --trigger "every 14 minutes" \
  --action "shell:curl -s -o /dev/null -w '%{http_code}' https://YOUR-RENDER-NAME.onrender.com/"
```

### Option 2: External uptime monitor
Use a free uptime monitor (UptimeRobot, cron-job.org, etc.) to request the service URL every
10–14 minutes. Render has no built-in keep-alive setting on the Free plan; anything that sends an
inbound HTTP request before the 15-minute idle threshold works.

### Option 3: Cron Job with cURL
If you have a server elsewhere, set up a cron job:
```bash
# Every 14 minutes
*/14 * * * * curl -s -o /dev/null -w "Status: %{http_code}\n" https://your-app.onrender.com/
```

## How It Works

### Render Free Tier Sleep Cycle
- **15 minutes** of no web traffic → dyno falls asleep
- **Next request** → dyno wakes up (30-60 second delay)
- **Keep-alive ping every 14 minutes** → dyno never sleeps

### Keep-Alive Schedule
| Interval | Purpose |
|---|---|
| Every 14 minutes | Ping the service before the 15-minute timeout |
| Result | Dyno stays awake continuously |
| Benefit | No cold start delays on requests |

## Configuration Steps

### Step 1: Get Your Render URL
After deploying, note your service URL:
- Format: `https://your-service-name.onrender.com`
- Example: `https://flameandgrill.onrender.com`

### Step 2: Set Up the Automation

**Using OpenCode:**
```bash
# Replace YOUR-RENDER-NAME with your actual name
opencode automation create \
  --name keep_render_awake \
  --trigger "every 14 minutes" \
  --action "shell:curl -s -o /dev/null -w 'HTTP %{http_code}' https://YOUR-RENDER-NAME.onrender.com/"
```

### Step 3: Verify
- Place a test order or visit your site
- Check that the dyno stays awake
- The automation ping should show `HTTP 200` or `HTTP 301`

## Integration with Django-Q + Neon PostgreSQL

Your Flame and Grill app has two independent reliability layers:

1. **Django-Q with the ORM broker**
   - Tasks are stored in Neon PostgreSQL, so no Redis server is needed
   - On the free tier `start.sh` runs `qcluster` and Gunicorn in the same Web Service
   - `qcluster` also drives the scheduler, so overdue retries are swept while the service is awake
   - On a paid plan, `qcluster` runs as its own Background Worker and the web service sets
     `RUN_QCLUSTER=false`
   - `Q_CLUSTER_SYNC=true` remains an option for local runs without `qcluster`

2. **Keep-Alive Automation**
   - Prevents the Render web service from sleeping
   - Keeps Gunicorn and the bundled `qcluster`/scheduler running, so scheduled retries keep firing
   - If the service does sleep, the queue pauses and resumes on the next request; nothing is lost

## Testing the Keep-Alive

After setting up, verify:
1. Visit `https://YOUR-APP.onrender.com/`
2. Wait 14 minutes
3. Visit again - should load quickly (dyno still awake)
4. If dyno slept, you'll see a brief delay while it wakes

## Troubleshooting

**If keep-alive isn't working:**
- Check the automation is running (OpenCode dashboard)
- Verify the Render URL is correct
- Ensure the service is deployed (not just local)
- Check Render dashboard → Logs for any errors

**If dyno still sleeps:**
- Render's free tier sleep timing may vary
- Use an external monitor or the automation above; there is no Render built-in keep-alive
- Add a simple health endpoint: `@app.get('/health')` in Django

## Cost
- **Free**: OpenCode automation tier (included)
- **Free**: Render.com keeps dyno awake with keep-alive
- **Total**: $0/month (both services remain free)

One caveat: an always-awake Free web service consumes roughly 720–744 of the 750 Free instance
hours a workspace gets each month. Keep a single Free service; a second one, or a long month,
can exhaust the allowance and Render suspends Free web services until the next month.

## Complete Deployment Checklist

```
[ ] Deploy to Render.com free tier
[ ] Set environment variables (DATABASE_URL, DJANGO_SECRET_KEY, etc.)
[ ] Configure Django-Q: Q_CLUSTER_SYNC=false and start command `bash start.sh`
[ ] Set up keep-alive automation (every 14 minutes)
[ ] Test: place order → email sends → service stays awake
[ ] Verify: Django admin → notifications → rows change state
```

---
**Render free-tier checklist:**
Your app runs with:
✅ Django-Q + Neon PostgreSQL (task queue, ORM broker)
✅ `qcluster` runs alongside Gunicorn in the web service (`Q_CLUSTER_SYNC=false`)
✅ Keep-alive automation (prevents sleeping)
✅ No Redis server needed
✅ Full notification functionality
