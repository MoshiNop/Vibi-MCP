# Vibi Pro Audio MCP Server

A Python MCP (Model Context Protocol) server that connects **Claude Desktop** and **Claude Code** to **Vibi Pro** (`https://api.vibi.pro`), covering all 35 documented API endpoints plus Vibi UI workflows (**Split Scenes** and **SRT to Speech**).

---

## One-Click Setup & Launch (3 `.bat` Scripts)

1. **`install_requirements.bat`** — Verifies Python, creates `.venv`, installs dependencies, sets up `.env` & output folder, verifies `ffmpeg` and your Vibi API key, and runs self-tests.
2. **`connect_claude_desktop.bat`** — Registers `vibi-audio` in Claude Desktop (MSIX & classic paths) and prints the command to connect any other `stdio` agent (Claude Code CLI, Cursor, Windsurf, etc.). Restart Claude Desktop after running.
3. **`start_server.bat`** — Starts the standalone HTTP MCP server at `http://127.0.0.1:8765/mcp` (`streamable-http` transport) so any HTTP-capable agent/client can connect.

### Claude Code CLI (or any `stdio` MCP client)
```bash
claude mcp add -s user vibi-audio -e VIBI_API_KEY=YOUR_API_KEY -e VIBI_OUTPUT_DIR="E:\Projects\MCP\Vibi-audio" -e PYTHONPATH="E:\Projects\MCP" -- "E:\Projects\MCP\.venv\Scripts\python.exe" -m vibi_mcp.server
```

---

## Supported Features & Tools

| Category | Tools |
|---|---|
| **Account, Config & API Keys** | `get_server_info`, `get_account_info`, `get_api_key`, `regenerate_api_key` |
| **Discovery** | `list_models`, `list_languages`, `list_elevenlabs_default_voices`, `list_elevenlabs_shared_voices`, `list_minimax_system_voices`, `list_capcut_system_voices` |
| **Voice Cloning (MiniMax)** | `list_minimax_cloned_voices`, `clone_minimax_voice`, `retry_minimax_voice_clone`, `delete_minimax_cloned_voice` |
| **Text to Speech & Workflows** | `text_to_speech` (raw text or `.txt`/`.md`/`.srt`), `split_scenes_to_speech`, `srt_to_speech` (`native` default single task, `continuous`, or `local_stitch`), `get_tts_history`, `get_tts_task`, `retry_tts_task`, `delete_tts_task` |
| **Dialogue** | `create_dialogue` (multi-speaker scripts across ElevenLabs, MiniMax, and CapCut) |
| **AI Dubbing** | `dub_media` (3-step chunked upload for video/audio up to 2GB + `.srt` export), `get_dubbing_history`, `get_dubbing_task`, `retry_dubbing_task`, `delete_dubbing_task` |
| **Speech to Text** | `speech_to_text` (Scribe v2, diarization, keyterms, entity detection/redaction, `.srt`/`.txt`/`.docx`/`.html`/`.pdf` exports), `get_transcription`, `list_transcriptions`, `delete_transcription` |
| **Voice Changer** | `voice_changer` (ElevenLabs speech-to-speech), `get_voice_changer_history`, `get_voice_changer_history_detail`, `retry_voice_changer_task`, `delete_voice_changer_task` |

---

## Example Prompts for Claude

- **Prompt / Command:** *"Check my Vibi credits, find a deep British male voice, and generate an MP3 saying 'Welcome to our channel'."*
- **`.txt` Script:** *"Read `D:\scripts\narration.txt`, split it into scenes, and generate a merged MP3 using MiniMax `speech-2.8-hd`."*
- **`.srt` Subtitles:** *"Convert `D:\subtitles\intro.srt` into timed speech audio aligned to the subtitle timestamps."*
- **Video / Audio:** *"Transcribe `D:\videos\clip.mp4` into an SRT file, or dub it from English into Spanish."*
- **Multi-Speaker Dialogue:** *"Create a podcast dialogue between Alice and Bob using two different voices with a 0.5s pause between turns."*
- **Voice Cloning:** *"Clone a MiniMax voice from `D:\samples\my_voice.mp3` named 'Narrator' and read this paragraph with it."*

Generated files are saved to the directory configured in `VIBI_OUTPUT_DIR` (or `./output` by default).

---

## Use Without MCP (Command Line / Claude Cloud)

Every MCP tool can also be run directly from the command line with `vibi_mcp/cli.py`.
It calls the **same tool functions** as the MCP server, so all features behave identically
(including `srt_to_speech` native mode, dialogue, dubbing, speech-to-text and voice changer).
This is how Claude works when your PC is off: it clones this repo into its cloud workspace,
runs the tool, and downloads the audio straight into that workspace.

```bash
python -m vibi_mcp.cli list                       # all tools
python -m vibi_mcp.cli describe srt_to_speech     # parameters of one tool
python -m vibi_mcp.cli check                      # verify the API key

# SRT -> one timestamp-aligned MP3 (native mode)
python -m vibi_mcp.cli --output-dir ./out srt_to_speech \
  --set voice_id=VOICE_ID --set language_code=bn --set srt_file_path=lesson.srt

# Any tool with JSON arguments
python -m vibi_mcp.cli text_to_speech --json '{"voice_id": "VOICE_ID", "text": "Hello", "language_code": "en"}'
```

- The API key comes from the `VIBI_API_KEY` environment variable (or `.env`); it is never passed on the command line.
- Output is JSON on stdout; errors are JSON on stderr with exit code 1 (exit code 2 = bad arguments).
- `--set key=value` values are parsed as JSON unless the parameter is a string, so numeric voice IDs stay strings.

### Letting Claude use it from the cloud (PC off)

1. In Claude **Settings → Capabilities**, allow network access for code execution to
   **package managers** (PyPI, for `httpx`) and the domain **`api.vibi.pro`** (API calls *and* audio downloads).
2. Start a new chat and ask Claude to use the `MoshiNop/Vibi-MCP` repo. Claude clones it,
   installs `requirements.txt`, and runs `python -m vibi_mcp.cli ...`.
3. Give Claude the API key in that chat when asked (it is set as `VIBI_API_KEY` for the command only).
   Do not commit the key; `.env` is git-ignored.

---

## Deploying on Another PC

See [SETUP_ANOTHER_PC.md](SETUP_ANOTHER_PC.md).
