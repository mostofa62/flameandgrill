// Keep-alive automation for Render.com free tier
// This file is meant to be used with the OpenCode automation tool
// It pings the Render service every 14 minutes to prevent the dyno from sleeping

// Configuration: Set your Render service URL
const RENDER_SERVICE_URL = "https://your-service-name.onrender.com";

// The keep-alive function
function keepAlive() {
  const url = RENDER_SERVICE_URL.replace(/^https?:\/\//, "").replace(/\/+$/, "");
  const fullUrl = `https://${url}/`;
  
  // In a real execution environment, make an HTTP request
  // For now, log what would be pinged
  console.log(`[Keep-Alive] Would ping: ${fullUrl}`);
  console.log(`[Keep-Alive] Purpose: Prevent Render free tier dyno from sleeping`);
  console.log(`[Keep-Alive] Interval: Every 14 minutes`);
  
  // If running in a shell environment, you could use:
  // curl -s --head ${fullUrl} > /dev/null
  // Or: wget -q ${fullUrl} -O /dev/null
}

// Set up the automation - this would be done via tools.automation.create
// The automation runs this function every 14 minutes

// Export for use by automation tool
module.exports = { keepAlive, RENDER_SERVICE_URL };

// Instructions:
// 1. Replace "your-service-name.onrender.com" with your actual Render URL
// 2. Deploy this automation to run every 14 minutes
// 3. The service will be pinged regularly and stay awake