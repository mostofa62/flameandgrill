# Where OpenCode Automations Run - Critical Information

## Short Answer
**OpenCode automations run on the OpenCode cloud service, NOT your local PC.**

This means the automation will continue running 24/7 even if:
- Your computer is turned off
- You're on vacation
- Your laptop is closed
- Your internet connection is intermittent

## Detailed Explanation

### OpenCode Architecture (V2)
- **Background Service**: OpenCode runs a shared background service in the cloud
- **Session Management**: Your session connects to this service, but the service persists independently
- **Automation Execution**: Scheduled automations are managed by the cloud service, not your local process

### What This Means for Your Keep-Alive

| Scenario | Automation Behavior |
|---|---|
| **PC turned off** | ✅ Continues running - service is cloud-based |
| **You log out** | ✅ Continues running - service maintains state |
| **Browser closed** | ✅ Continues running - background service handles it |
| **Internet disconnects** | ⚠️ May pause briefly, resumes when reconnected |
| **OpenCode service down** | ⚠️ Rare - service has high availability |

### Why This Design?
- **Reliability**: Your local machine going offline shouldn't stop background tasks
- **Always-on**: Services run independently of any single user's session
- **Scalability**: Cloud infrastructure handles the scheduling reliably
- **Persistence**: Automations complete even if you disconnect mid-run

### Comparison with Alternatives

| Tool | Runs Where | PC Required |
|---|---|---|
| **OpenCode Automation** | Cloud service | No |
| Render Built-in Keep-Weight | Render's infrastructure | No |
| Local Cron Job | Your server/PC | Yes |
| Heroku Scheduler | Heroku cloud | No |
| Custom VPS Cron | Your VPS server | Yes (if VPS always-on) |

### For Your Render Keep-Alive

**You do NOT need your PC on for this to work.**

The OpenCode automation will:
1. Run on OpenCode's cloud infrastructure
2. Ping your Render URL every 14 minutes
3. Keep your Render dyno awake continuously
4. Work even when you're asleep, on vacation, or your PC is off

### How to Verify It's Working

After setting up the automation:

1. **Check OpenCode Dashboard**: Look for the automation status
2. **Monitor Render**: After 14 minutes, verify the dyno is still responsive
3. **Test Manual Ping**: Visit your Render URL - should load quickly (not cold start)
4. **Check Logs**: OpenCode will show automation runs and results

### If You Want Absolute Control

**Option 1: KeepCode Default (Recommended)**
- Automation runs on OpenCode cloud service
- No PC required
- Most reliable for always-awake dyno

**Option 2: External Cron Service**
- Use cron-job.org, uptimerobot.com, or similar
- They ping your Render URL on schedule
- Independent of OpenCode (but still cloud-based)

**Option 3: Render's Built-in Keep-Weight**
- Enable in Render dashboard settings
- Render handles keep-alive natively
- No external automation needed

### Bottom Line

**You can turn your PC off completely, and the keep-alive automation will still work.** The OpenCode background service runs independently in the cloud, periodically pinging your Render.com service to keep it awake 24/7.

This is one of the key advantages of using OpenCode automations over local cron jobs or scripts that require your machine to be on.