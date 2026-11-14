# LearnLoop Deployment Configuration
# Streamable HTTP MCP & Mission Control Distribution Strategy

## Unified HTTP Architecture

LearnLoop provides a unified single-port (`8765`) local and remote architecture running on Starlette / FastAPI and FastMCP Streamable HTTP.

### Endpoints (Port 8765)
1. **GET /** - Mission Control Web Dashboard & Concept Graph
2. **GET /setup** - Interactive Setup Wizard
3. **GET /health** - Health check and SQLite database path
4. **GET /mcp** & **POST /mcp** - Standard FastMCP Streamable HTTP transport (JSON-RPC session negotiation, tool discovery, and execution)
5. **GET /api/projects** - Registered projects and git telemetry
6. **GET /api/sessions** - Active coding sessions and ADR decisions
7. **GET /api/events** - Unified event bus stream
8. **POST /api/record-commit** - Hook ingestion endpoint for git post-commit tracking
9. **GET /rules** - Raw canonical `AGENTS.md` rules

---

## Local-First Binding & Container Deployment

### Local Desktop / Bare-Metal Security
By default, the LearnLoop daemon and HTTP server bind strictly to `127.0.0.1` on port `8765`. This ensures that local machines, AI assistants, and local browser dashboards have complete access, while nothing is exposed to other devices on the local Wi-Fi or LAN.

DNS-rebinding protection is enabled by default in the MCP transport security layer, strictly validating that incoming `Host` headers match `127.0.0.1`, `localhost`, or `[::1]`.

### Docker & Cloud Containers
When running inside a Docker container or Kubernetes pod, the container bridge network requires binding to `0.0.0.0` so host port forwarding (e.g., `-p 8765:8765`) can route traffic through `eth0` into the container. Set the environment variable `LEARNLOOP_HTTP_HOST=0.0.0.0` or pass `--host 0.0.0.0`.

#### Dockerfile Example
```dockerfile
FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY . .

# Create non-root user and persistent data directory
RUN mkdir -p /data && useradd -m -u 1000 learnloop && chown -R learnloop:learnloop /data /app
USER learnloop

# Environment variables: bind to 0.0.0.0 inside container
ENV LEARNLOOP_HTTP_HOST=0.0.0.0
ENV LEARNLOOP_HTTP_PORT=8765
ENV LEARNLOOP_DB_PATH=/data/learnloop.db
ENV LEARNLOOP_DATA_DIR=/data

# Expose unified port
EXPOSE 8765

# Start unified server
CMD ["learnloop", "http", "--host", "0.0.0.0", "--port", "8765"]
```

---

## Environment Variables

```bash
# Database & Storage
LEARNLOOP_DB_PATH=/data/learnloop.db
LEARNLOOP_DATA_DIR=/data

# Server & Network Topology
LEARNLOOP_HTTP_HOST=127.0.0.1   # Default loopback (use 0.0.0.0 inside Docker)
LEARNLOOP_HTTP_PORT=8765        # Unified port for Dashboard and MCP
```

---

## Cloud Deployment Platforms

### 1. **Fly.io**
```bash
fly launch --dockerfile Dockerfile
fly scale memory 256
fly deploy
```

### 2. **Railway.app**
```bash
railway init
railway add
railway up
```

---

## Remote Client Integration (When Running Remotely)

*Note: For local development on your machine, always use standard stdio transport (`learnloop serve`), which `learnloop init` configures automatically.*

When connecting from a remote client machine over the network to a central LearnLoop server:

### Direct Streamable HTTP (Supported Editors)
```json
{
  "mcpServers": {
    "learnloop": {
      "url": "http://<SERVER-HOST>:8765/mcp"
    }
  }
}
```

### Via Stdio Bridge (`mcp-remote`)
```json
{
  "mcpServers": {
    "learnloop": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "http://<SERVER-HOST>:8765/mcp"
      ]
    }
  }
}
```
