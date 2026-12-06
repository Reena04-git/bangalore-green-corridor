Project: multi-agent emergency green corridor for a real Bangalore area (Whitefield), SUMO 1.25 + TraCI in WSL Ubuntu.
Network: backend/network/whitefield/ (use the final merged .net.xml). Each real signalised junction = one agent.
Rules:
- Python 3.11+, type hints, docstrings, small functions, no hardcoded absolute paths (use relative paths / env vars).
- Only the SUMO implementation classes may call TraCI. Everything else uses SensorInterface / SignalControllerInterface.
- The ambulance MUST obey traffic signals (default speedMode). Never let it run red lights.
- Never skip min green, yellow or all-red, even later in emergency mode.
- Simulations are deterministic by seed. Same seeds for every controller compared.
- Never invent numbers. Report only values from commands you ran or files in results/.
- Run pytest / the commands yourself and show real output before saying anything works.
- All coordinates in outputs are lat/lon.