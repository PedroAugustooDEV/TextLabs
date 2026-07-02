"""
DubladorTikTok - app desktop para gerar narracoes TTS em MP3.

Tecnologias:
- customtkinter para a interface grafica.
- edge-tts para gerar voz com vozes gratuitas da Microsoft.
- asyncio para baixar blocos em paralelo com limite controlado.
- FFmpeg embutido ou local para juntar os blocos em um unico MP3.

Observacao importante:
O aplicativo final nao precisa de Python nem FFmpeg instalados quando compilado,
mas o edge-tts ainda precisa de internet para gerar as vozes.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import edge_tts


# Evita o erro "Event loop is closed" em algumas combinacoes de Windows,
# asyncio, interface grafica e bibliotecas de rede assincronas.
if sys.platform.startswith("win") and hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


APP_NAME = "TextLabs"
OUTPUT_NAME = "historia_pronta.mp3"
TEMP_DIR_NAME = "_tts_temp_gui"
PREVIEW_DIR_NAME = "dublador_tiktok_preview"
MAX_CHARS_PER_BLOCK = 250
MAX_RETRIES = 3
MAX_PARALLEL_DOWNLOADS = 5
VOICE_CACHE_NAME = "edge_voices_cache.json"
VOICE_LOCALES = {"pt-BR", "en-US"}
PREVIEW_WORD_LIMIT = 28

# Mantido para compatibilidade com testes/scripts antigos.
LEGACY_VOICE_ALIASES = {
    "Antonio - masculino": "pt-BR-AntonioNeural",
    "Francisca - feminino": "pt-BR-FranciscaNeural",
    "Thalita - feminino": "pt-BR-ThalitaMultilingualNeural",
}
VOICES = LEGACY_VOICE_ALIASES.copy()

# Fallback funcional caso o app abra sem internet ou a listagem de vozes falhe.
# Quando ha internet, o app substitui esta lista pelo catalogo atual do edge-tts.
FALLBACK_VOICE_CATALOG = [
    {"short_name": "pt-BR-AntonioNeural", "locale": "pt-BR", "gender": "Male", "categories": ["General"], "personalities": ["Friendly", "Positive"]},
    {"short_name": "pt-BR-FranciscaNeural", "locale": "pt-BR", "gender": "Female", "categories": ["General"], "personalities": ["Friendly", "Positive"]},
    {"short_name": "pt-BR-ThalitaMultilingualNeural", "locale": "pt-BR", "gender": "Female", "categories": ["General"], "personalities": ["Friendly", "Positive"]},
    {"short_name": "en-US-AnaNeural", "locale": "en-US", "gender": "Female", "categories": ["Cartoon", "Conversation"], "personalities": ["Cute"]},
    {"short_name": "en-US-AndrewNeural", "locale": "en-US", "gender": "Male", "categories": ["Conversation", "Copilot"], "personalities": ["Warm", "Confident"]},
    {"short_name": "en-US-AriaNeural", "locale": "en-US", "gender": "Female", "categories": ["News", "Novel"], "personalities": ["Positive", "Confident"]},
    {"short_name": "en-US-AvaNeural", "locale": "en-US", "gender": "Female", "categories": ["Conversation", "Copilot"], "personalities": ["Expressive", "Friendly"]},
    {"short_name": "en-US-BrianNeural", "locale": "en-US", "gender": "Male", "categories": ["Conversation", "Copilot"], "personalities": ["Approachable", "Casual"]},
    {"short_name": "en-US-ChristopherNeural", "locale": "en-US", "gender": "Male", "categories": ["News", "Novel"], "personalities": ["Reliable", "Authority"]},
    {"short_name": "en-US-EmmaNeural", "locale": "en-US", "gender": "Female", "categories": ["Conversation", "Copilot"], "personalities": ["Cheerful", "Clear"]},
    {"short_name": "en-US-EricNeural", "locale": "en-US", "gender": "Male", "categories": ["News", "Novel"], "personalities": ["Rational"]},
    {"short_name": "en-US-GuyNeural", "locale": "en-US", "gender": "Male", "categories": ["News", "Novel"], "personalities": ["Passion"]},
    {"short_name": "en-US-JennyNeural", "locale": "en-US", "gender": "Female", "categories": ["General"], "personalities": ["Friendly", "Comfort"]},
    {"short_name": "en-US-MichelleNeural", "locale": "en-US", "gender": "Female", "categories": ["News", "Novel"], "personalities": ["Friendly", "Pleasant"]},
    {"short_name": "en-US-RogerNeural", "locale": "en-US", "gender": "Male", "categories": ["News", "Novel"], "personalities": ["Lively"]},
    {"short_name": "en-US-SteffanNeural", "locale": "en-US", "gender": "Male", "categories": ["News", "Novel"], "personalities": ["Rational"]},
]


def app_dir() -> Path:
    """
    Retorna a pasta onde o app esta rodando.

    Em modo desenvolvimento, e a pasta do app.py.
    Em modo .exe, e a pasta onde fica o executavel.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(relative_path: str) -> Path:
    """
    Localiza arquivos empacotados pelo PyInstaller.

    Quando compilado, o PyInstaller extrai/organiza recursos em sys._MEIPASS.
    Quando rodando direto pelo Python, usamos a pasta normal do projeto.
    """
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / relative_path
    return app_dir() / relative_path


def voice_cache_path() -> Path:
    """Arquivo local usado para guardar a ultima lista de vozes obtida online."""
    return app_dir() / VOICE_CACHE_NAME


def voice_short_display_name(short_name: str, locale: str) -> str:
    """
    Converte en-US-AvaMultilingualNeural em Ava Multilingual.

    O ShortName real continua sendo usado internamente pelo edge-tts.
    """
    name = short_name
    prefix = f"{locale}-"

    if name.startswith(prefix):
        name = name[len(prefix):]

    name = name.replace("Multilingual", " Multilingual")
    name = name.replace("Neural", "")
    return name.strip()


def locale_label(locale: str) -> str:
    """Padroniza pt-BR como PT-BR e en-US como EN-US."""
    return locale.upper()


def gender_label(gender: str) -> str:
    """Converte o genero tecnico do edge-tts para o texto exibido na UI."""
    normalized = gender.lower()

    if normalized == "female":
        return "Feminino"

    if normalized == "male":
        return "Masculino"

    return "Neutro"


def voice_label(voice: dict) -> str:
    """Cria um rotulo padronizado para o menu de vozes."""
    short_name = str(voice.get("short_name", ""))
    locale = str(voice.get("locale", ""))
    gender = str(voice.get("gender", ""))
    name = voice_short_display_name(short_name, locale)
    return f"{locale_label(locale)} | {name} - {gender_label(gender)}"


def sort_voice_catalog(catalog: list[dict]) -> list[dict]:
    """Remove duplicadas e ordena pt-BR primeiro, depois en-US."""
    deduped: dict[str, dict] = {}

    for voice in catalog:
        short_name = str(voice.get("short_name", "")).strip()
        locale = str(voice.get("locale", "")).strip()

        if not short_name or locale not in VOICE_LOCALES:
            continue

        deduped[short_name] = {
            "short_name": short_name,
            "locale": locale,
            "gender": str(voice.get("gender", "")).strip() or "Unknown",
            "categories": list(voice.get("categories") or []),
            "personalities": list(voice.get("personalities") or []),
        }

    locale_order = {"pt-BR": 0, "en-US": 1}
    return sorted(
        deduped.values(),
        key=lambda voice: (
            locale_order.get(str(voice.get("locale")), 99),
            voice_short_display_name(str(voice.get("short_name")), str(voice.get("locale"))),
        ),
    )


def voice_map_from_catalog(catalog: list[dict]) -> dict[str, str]:
    """Transforma catalogo de vozes em label -> ShortName."""
    return {voice_label(voice): str(voice["short_name"]) for voice in sort_voice_catalog(catalog)}


def load_voice_cache() -> list[dict] | None:
    """Carrega o cache de vozes, se ele existir e estiver valido."""
    try:
        cache_file = voice_cache_path()
        if not cache_file.exists():
            return None

        data = json.loads(cache_file.read_text(encoding="utf-8"))
        voices = data.get("voices")
        if not isinstance(voices, list):
            return None

        catalog = sort_voice_catalog(voices)
        return catalog or None

    except Exception:
        return None


def save_voice_cache(catalog: list[dict]) -> None:
    """Salva cache sem derrubar o app caso a pasta nao seja gravavel."""
    try:
        payload = {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "locales": sorted(VOICE_LOCALES),
            "voices": sort_voice_catalog(catalog),
        }
        voice_cache_path().write_text(
            json.dumps(payload, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def initial_voice_catalog() -> list[dict]:
    """Usa cache quando existir; caso contrario, usa fallback embutido."""
    cached = load_voice_cache()
    if cached:
        return cached
    return sort_voice_catalog(FALLBACK_VOICE_CATALOG)


async def fetch_edge_voice_catalog() -> list[dict]:
    """
    Busca todas as vozes pt-BR e en-US expostas pelo edge-tts no momento.

    A disponibilidade pode mudar com o servico da Microsoft, por isso a busca
    dinamica e melhor do que manter uma lista fixa no codigo.
    """
    voices = await edge_tts.list_voices()
    catalog: list[dict] = []

    for voice in voices:
        locale = voice.get("Locale")
        if locale not in VOICE_LOCALES:
            continue

        voice_tag = voice.get("VoiceTag") or {}
        catalog.append(
            {
                "short_name": voice.get("ShortName", ""),
                "locale": locale,
                "gender": voice.get("Gender", ""),
                "categories": voice_tag.get("ContentCategories") or [],
                "personalities": voice_tag.get("VoicePersonalities") or [],
            }
        )

    return sort_voice_catalog(catalog)


def find_ffmpeg() -> Path:
    """
    Procura o ffmpeg.exe em locais seguros e previsiveis.

    Ordem:
    1. Dentro do pacote PyInstaller, via sys._MEIPASS.
    2. Na mesma pasta do app.py ou do .exe.
    3. No PATH do Windows, apenas para facilitar testes em desenvolvimento.
    """
    candidates = [
        resource_path("ffmpeg.exe"),
        app_dir() / "ffmpeg.exe",
    ]

    ffmpeg_from_path = shutil.which("ffmpeg")
    if ffmpeg_from_path:
        candidates.append(Path(ffmpeg_from_path))

    for candidate in candidates:
        if candidate.exists():
            return candidate

    raise FileNotFoundError(
        "Nao encontrei o ffmpeg.exe. Coloque o ffmpeg.exe na mesma pasta do app.py "
        "antes de testar/compilar, ou embuta com --add-binary."
    )


def clean_text(text: str) -> str:
    """
    Limpa emojis, simbolos, caracteres invisiveis e quebras irregulares.

    Mantemos letras, numeros, pontuacao comum e espacos. Isso reduz muito a
    chance de o TTS travar por causa de caracteres copiados de redes sociais.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    cleaned_chars: list[str] = []

    for char in text:
        category = unicodedata.category(char)

        if char == "\n":
            cleaned_chars.append(" ")
            continue

        if category.startswith("C"):
            continue

        if category.startswith("S"):
            continue

        if category[0] in {"L", "N", "P", "Z"}:
            cleaned_chars.append(char)

    text = "".join(cleaned_chars)
    text = re.sub(r"[!?]+", ".", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    text = re.sub(r"\.{2,}", ".", text)

    return text.strip()


def split_long_sentence(sentence: str, limit: int = MAX_CHARS_PER_BLOCK) -> list[str]:
    """
    Quebra frases maiores que o limite sem cortar palavras sempre que possivel.
    """
    parts: list[str] = []
    remaining = sentence.strip()

    while len(remaining) > limit:
        cut_position = remaining.rfind(" ", 0, limit + 1)
        if cut_position == -1:
            cut_position = limit

        part = remaining[:cut_position].strip()
        if part:
            parts.append(part)

        remaining = remaining[cut_position:].strip()

    if remaining:
        parts.append(remaining)

    return parts


def split_into_blocks(text: str, limit: int = MAX_CHARS_PER_BLOCK) -> list[str]:
    """
    Divide o roteiro em blocos de ate 250 caracteres.

    Regra principal: dividir por ponto final.
    Protecao extra: se uma frase passar de 250 caracteres, quebramos por espaco.
    """
    blocks: list[str] = []
    current_block = ""

    sentences = [sentence.strip() for sentence in text.split(".") if sentence.strip()]

    for sentence in sentences:
        sentence_with_dot = f"{sentence}."

        if len(sentence_with_dot) > limit:
            if current_block:
                blocks.append(current_block)
                current_block = ""

            blocks.extend(split_long_sentence(sentence_with_dot, limit))
            continue

        candidate = f"{current_block} {sentence_with_dot}".strip()

        if len(candidate) <= limit:
            current_block = candidate
        else:
            if current_block:
                blocks.append(current_block)
            current_block = sentence_with_dot

    if current_block:
        blocks.append(current_block)

    return blocks


def build_preview_text(raw_text: str, word_limit: int = PREVIEW_WORD_LIMIT) -> str:
    """
    Usa o comeco do roteiro como texto de pre-visualizacao.

    Cortar por palavras e mais previsivel que tentar acertar exatamente 7
    segundos, porque a duracao muda conforme voz, velocidade, idioma e pontuacao.
    """
    cleaned_text = clean_text(raw_text)
    if not cleaned_text:
        return ""

    words = cleaned_text.split()
    preview = " ".join(words[:word_limit]).strip()

    if preview and preview[-1] not in ".;,:":
        preview += "."

    return preview


def format_rate(value: int) -> str:
    """Converte 14 em '+14%', formato exigido pelo edge-tts."""
    return f"+{int(value)}%"


def format_pitch(value: int) -> str:
    """Converte -5 em '-5Hz' e 12 em '+12Hz', formato exigido pelo edge-tts."""
    value = int(value)
    sign = "+" if value >= 0 else ""
    return f"{sign}{value}Hz"


def ffmpeg_concat_path(path: Path) -> str:
    """
    Formata o caminho para o arquivo de lista do FFmpeg.

    O concat demuxer aceita melhor caminhos em estilo POSIX, mesmo no Windows.
    """
    return path.resolve().as_posix().replace("'", "'\\''")


async def generate_block_audio(
    *,
    text: str,
    output_path: Path,
    block_index: int,
    total_blocks: int,
    voice: str,
    rate: str,
    pitch: str,
    semaphore: asyncio.Semaphore,
    log: callable,
) -> Path:
    """
    Gera o MP3 de um bloco com retry e limite de concorrencia.

    O semaphore garante no maximo 5 geracoes simultaneas, reduzindo risco de
    rate limit e falhas intermitentes no servico da Microsoft.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            log(f"Bloco {block_index}/{total_blocks}: gerando tentativa {attempt}...")

            async with semaphore:
                communicator = edge_tts.Communicate(
                    text=text,
                    voice=voice,
                    rate=rate,
                    pitch=pitch,
                    connect_timeout=10,
                    receive_timeout=60,
                )
                await communicator.save(str(output_path))

            log(f"Bloco {block_index}/{total_blocks}: pronto.")
            return output_path

        except Exception as error:
            log(f"Bloco {block_index}/{total_blocks}: falhou tentativa {attempt}: {error}")

            if attempt == MAX_RETRIES:
                raise RuntimeError(
                    f"O bloco {block_index} falhou apos {MAX_RETRIES} tentativas. "
                    "Verifique a internet e tente novamente."
                ) from error

            await asyncio.sleep(2 * attempt)

    return output_path


def merge_audio_files(ffmpeg_path: Path, audio_files: list[Path], output_path: Path, temp_dir: Path) -> None:
    """
    Junta os MP3 temporarios em um unico arquivo final usando FFmpeg.
    """
    list_file = temp_dir / "lista_ffmpeg.txt"
    lines = [f"file '{ffmpeg_concat_path(audio_file)}'" for audio_file in audio_files]
    list_file.write_text("\n".join(lines), encoding="utf-8")

    command = [
        str(ffmpeg_path),
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c",
        "copy",
        str(output_path),
    ]

    creation_flags = 0
    if sys.platform.startswith("win"):
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=creation_flags,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "O FFmpeg falhou ao juntar os audios.\n"
            f"Detalhes tecnicos:\n{result.stderr.strip()}"
        )


def preview_dir() -> Path:
    """Pasta temporaria do Windows usada apenas para a pre-visualizacao."""
    return Path(tempfile.gettempdir()) / PREVIEW_DIR_NAME


def stop_preview_audio() -> None:
    """Para a pre-visualizacao atual, quando o Windows oferece winsound."""
    if sys.platform.startswith("win"):
        try:
            import winsound

            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass


def play_preview_audio(wav_path: Path) -> None:
    """
    Toca um WAV temporario sem abrir player externo e sem criar arquivo visivel.

    O edge-tts gera MP3; convertemos para WAV porque winsound toca WAV de forma
    nativa no Windows sem dependencias extras.
    """
    if not sys.platform.startswith("win"):
        raise RuntimeError("A pre-visualizacao embutida foi preparada para Windows.")

    import winsound

    winsound.PlaySound(str(wav_path), winsound.SND_FILENAME | winsound.SND_ASYNC)


async def generate_preview_audio(*, text: str, voice: str, rate: str, pitch: str) -> Path:
    """
    Gera uma amostra curta da voz em uma pasta temporaria e retorna o WAV pronto.
    """
    stop_preview_audio()

    temp_dir = preview_dir()
    if temp_dir.exists():
        shutil.rmtree(temp_dir, ignore_errors=True)
    temp_dir.mkdir(parents=True, exist_ok=True)

    mp3_path = temp_dir / "preview.mp3"
    wav_path = temp_dir / "preview.wav"

    communicator = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=rate,
        pitch=pitch,
        connect_timeout=10,
        receive_timeout=45,
    )
    await communicator.save(str(mp3_path))

    ffmpeg_path = find_ffmpeg()
    command = [
        str(ffmpeg_path),
        "-y",
        "-i",
        str(mp3_path),
        "-ar",
        "44100",
        "-ac",
        "2",
        str(wav_path),
    ]

    creation_flags = 0
    if sys.platform.startswith("win"):
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=creation_flags,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Nao consegui preparar a pre-visualizacao com FFmpeg.\n"
            f"Detalhes tecnicos:\n{result.stderr.strip()}"
        )

    return wav_path


async def generate_dubbing(
    *,
    raw_text: str,
    voice: str,
    rate: str,
    pitch: str,
    output_dir: Path,
    log: callable,
    progress: callable,
) -> Path:
    """
    Pipeline completo de geracao:
    limpa texto, fatia em blocos, gera MP3s em paralelo e junta com FFmpeg.
    """
    cleaned_text = clean_text(raw_text)
    if not cleaned_text:
        raise ValueError("O roteiro ficou vazio depois da limpeza.")

    blocks = split_into_blocks(cleaned_text)
    if not blocks:
        raise ValueError("Nao consegui dividir o roteiro em blocos validos.")

    ffmpeg_path = find_ffmpeg()
    temp_dir = output_dir / TEMP_DIR_NAME
    output_path = output_dir / OUTPUT_NAME

    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)

    progress(0, f"0/{len(blocks)}")
    log(f"Texto limpo: {len(cleaned_text)} caracteres.")
    log(f"Blocos criados: {len(blocks)}.")
    log(f"Voz: {voice} | Velocidade: {rate} | Afinacao: {pitch}.")
    log(f"FFmpeg: {ffmpeg_path}")

    semaphore = asyncio.Semaphore(MAX_PARALLEL_DOWNLOADS)
    completed_blocks = 0

    async def generate_one(index: int, block: str) -> Path:
        nonlocal completed_blocks

        block_path = temp_dir / f"bloco_{index:04d}.mp3"
        result_path = await generate_block_audio(
            text=block,
            output_path=block_path,
            block_index=index,
            total_blocks=len(blocks),
            voice=voice,
            rate=rate,
            pitch=pitch,
            semaphore=semaphore,
            log=log,
        )

        completed_blocks += 1
        progress(completed_blocks / len(blocks), f"{completed_blocks}/{len(blocks)}")
        return result_path

    try:
        tasks = [generate_one(index, block) for index, block in enumerate(blocks, start=1)]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        errors = [result for result in results if isinstance(result, Exception)]
        if errors:
            raise RuntimeError(str(errors[0]))

        audio_files = [Path(result) for result in results]

        log("Juntando audios temporarios...")
        merge_audio_files(ffmpeg_path, audio_files, output_path, temp_dir)

        log(f"Arquivo final criado: {output_path}")
        return output_path

    finally:
        if temp_dir.exists():
            shutil.rmtree(temp_dir)


class DublagemApp(ctk.CTk):
    """Interface grafica do aplicativo."""

    def __init__(self) -> None:
        super().__init__()

        ctk.set_appearance_mode("light")

        self.title(APP_NAME)
        self.geometry("1500x820")
        self.minsize(1180, 720)

        self.output_dir = app_dir()
        self.worker_thread: threading.Thread | None = None
        self.voice_thread: threading.Thread | None = None
        self.preview_thread: threading.Thread | None = None
        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.voice_catalog = initial_voice_catalog()
        self.voice_map = voice_map_from_catalog(self.voice_catalog)

        self.bg_color = "#F7F6F2"
        self.panel_color = "#FFFFFF"
        self.panel_alt = "#F1F0EC"
        self.border_color = "#E1DFD8"
        self.text_color = "#111111"
        self.muted_color = "#696966"
        self.accent_color = "#111111"
        self.accent_hover = "#2A2A2A"

        self.configure(fg_color=self.bg_color)
        self._build_layout()
        self._load_initial_script()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._process_ui_queue)
        self.after(350, self._start_voice_refresh)

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        voice_values = list(self.voice_map.keys())
        default_voice = voice_values[0] if voice_values else "PT-BR | Antonio - Masculino"
        self.voice_var = ctk.StringVar(value=default_voice)

        header = ctk.CTkFrame(self, fg_color=self.bg_color)
        header.grid(row=0, column=0, sticky="ew", padx=28, pady=(18, 4))
        header.grid_columnconfigure(0, weight=1)

        title = ctk.CTkLabel(
            header,
            text="TextLabs",
            font=ctk.CTkFont(size=36, weight="bold"),
            text_color=self.text_color,
        )
        title.grid(row=0, column=0, sticky="w")

        subtitle = ctk.CTkLabel(
            header,
            text="narre uma infinidade de textos, sua criatividade e o seu limite!",
            font=ctk.CTkFont(size=14),
            text_color=self.text_color,
        )
        subtitle.grid(row=1, column=0, sticky="w", pady=(4, 0))

        body = ctk.CTkFrame(self, fg_color=self.bg_color)
        body.grid(row=1, column=0, sticky="nsew", padx=28, pady=(4, 28))
        body.grid_columnconfigure(0, weight=58)
        body.grid_columnconfigure(1, weight=42)
        body.grid_rowconfigure(0, weight=1)

        editor_panel = ctk.CTkFrame(
            body,
            fg_color=self.panel_color,
            border_color=self.border_color,
            border_width=1,
            corner_radius=8,
        )
        editor_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        editor_panel.grid_columnconfigure(0, weight=1)
        editor_panel.grid_rowconfigure(1, weight=1)

        self.current_voice_title = ctk.CTkLabel(
            editor_panel,
            text=self.voice_var.get(),
            font=ctk.CTkFont(size=20),
            text_color=self.text_color,
        )
        self.current_voice_title.grid(row=0, column=0, sticky="ew", padx=18, pady=(22, 18))

        self.script_box = ctk.CTkTextbox(
            editor_panel,
            fg_color="#FFFFFF",
            text_color=self.text_color,
            border_color=self.border_color,
            border_width=1,
            corner_radius=10,
            font=ctk.CTkFont(size=14),
            wrap="word",
        )
        self.script_box.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 8))
        self.script_box.bind("<KeyRelease>", self._update_character_count)
        self.script_box.bind("<ButtonRelease>", self._update_character_count)

        editor_footer = ctk.CTkFrame(editor_panel, fg_color="transparent")
        editor_footer.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 16))
        editor_footer.grid_columnconfigure(0, weight=1)

        self.character_count_label = ctk.CTkLabel(
            editor_footer,
            text="0 caracteres",
            font=ctk.CTkFont(size=12),
            text_color=self.muted_color,
        )
        self.character_count_label.grid(row=0, column=1, sticky="e")

        side_panel = ctk.CTkFrame(body, fg_color=self.bg_color)
        side_panel.grid(row=0, column=1, sticky="nsew")
        side_panel.grid_columnconfigure(0, weight=1)
        side_panel.grid_rowconfigure(0, weight=1)

        controls = ctk.CTkFrame(
            side_panel,
            fg_color=self.panel_color,
            border_color=self.border_color,
            border_width=1,
            corner_radius=8,
        )
        controls.grid(row=0, column=0, sticky="nsew")
        controls.grid_columnconfigure(0, weight=1)

        controls_title = ctk.CTkLabel(
            controls,
            text="Voz e ritmo",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=self.text_color,
        )
        controls_title.grid(row=0, column=0, sticky="w", padx=18, pady=(16, 10))

        voice_label = ctk.CTkLabel(
            controls,
            text="Voz",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=self.muted_color,
        )
        voice_label.grid(row=1, column=0, sticky="w", padx=18, pady=(2, 6))

        self.voice_menu = ctk.CTkOptionMenu(
            controls,
            values=voice_values or [default_voice],
            variable=self.voice_var,
            fg_color=self.panel_alt,
            button_color=self.accent_color,
            button_hover_color=self.accent_hover,
            dropdown_fg_color=self.panel_alt,
            dropdown_hover_color="#E7E5DE",
            text_color=self.text_color,
            corner_radius=10,
            command=self._on_voice_change,
        )
        self.voice_menu.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 10))

        self.preview_button = ctk.CTkButton(
            controls,
            text="Prévia do texto",
            height=38,
            fg_color=self.panel_alt,
            hover_color="#E7E5DE",
            border_color=self.border_color,
            border_width=1,
            text_color=self.text_color,
            corner_radius=10,
            command=self._start_preview,
        )
        self.preview_button.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 16))

        rate_row = ctk.CTkFrame(controls, fg_color="transparent")
        rate_row.grid(row=4, column=0, sticky="ew", padx=18, pady=(2, 6))
        rate_row.grid_columnconfigure(0, weight=1)

        rate_label = ctk.CTkLabel(
            rate_row,
            text="Velocidade",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=self.muted_color,
        )
        rate_label.grid(row=0, column=0, sticky="w")

        self.rate_value = ctk.CTkLabel(
            rate_row,
            text="+14%",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=self.accent_color,
        )
        self.rate_value.grid(row=0, column=1, sticky="e")

        self.rate_slider = ctk.CTkSlider(
            controls,
            from_=0,
            to=50,
            number_of_steps=50,
            progress_color=self.accent_color,
            button_color=self.accent_color,
            button_hover_color=self.accent_hover,
            command=self._on_rate_change,
        )
        self.rate_slider.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 16))
        self.rate_slider.set(14)

        pitch_row = ctk.CTkFrame(controls, fg_color="transparent")
        pitch_row.grid(row=6, column=0, sticky="ew", padx=18, pady=(2, 6))
        pitch_row.grid_columnconfigure(0, weight=1)

        pitch_label = ctk.CTkLabel(
            pitch_row,
            text="Afinação",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=self.muted_color,
        )
        pitch_label.grid(row=0, column=0, sticky="w")

        self.pitch_value = ctk.CTkLabel(
            pitch_row,
            text="+0Hz",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=self.accent_color,
        )
        self.pitch_value.grid(row=0, column=1, sticky="e")

        self.pitch_slider = ctk.CTkSlider(
            controls,
            from_=-20,
            to=20,
            number_of_steps=40,
            progress_color=self.accent_color,
            button_color=self.accent_color,
            button_hover_color=self.accent_hover,
            command=self._on_pitch_change,
        )
        self.pitch_slider.grid(row=7, column=0, sticky="ew", padx=18, pady=(0, 16))
        self.pitch_slider.set(0)

        output_label = ctk.CTkLabel(
            controls,
            text="Saída",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=self.muted_color,
        )
        output_label.grid(row=8, column=0, sticky="w", padx=18, pady=(0, 6))

        output_row = ctk.CTkFrame(controls, fg_color="transparent")
        output_row.grid(row=9, column=0, sticky="ew", padx=18, pady=(0, 16))
        output_row.grid_columnconfigure(0, weight=1)

        self.output_label = ctk.CTkLabel(
            output_row,
            text=str(self.output_dir),
            font=ctk.CTkFont(size=12),
            text_color=self.muted_color,
            anchor="w",
        )
        self.output_label.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.output_button = ctk.CTkButton(
            output_row,
            text="Pasta",
            width=72,
            fg_color=self.panel_alt,
            hover_color="#E7E5DE",
            border_color=self.border_color,
            border_width=1,
            text_color=self.text_color,
            command=self._choose_output_dir,
        )
        self.output_button.grid(row=0, column=1, sticky="e")

        self.generate_button = ctk.CTkButton(
            controls,
            text="Gerar Dublagem",
            height=46,
            fg_color=self.accent_color,
            hover_color=self.accent_hover,
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=15, weight="bold"),
            corner_radius=12,
            command=self._start_generation,
        )
        self.generate_button.grid(row=10, column=0, sticky="ew", padx=18, pady=(4, 12))

        self.open_folder_button = ctk.CTkButton(
            controls,
            text="Abrir pasta",
            height=38,
            fg_color=self.panel_alt,
            hover_color="#E7E5DE",
            border_color=self.border_color,
            border_width=1,
            text_color=self.text_color,
            corner_radius=10,
            command=self._open_output_dir,
        )
        self.open_folder_button.grid(row=11, column=0, sticky="ew", padx=18, pady=(0, 12))

        self.progress_label = ctk.CTkLabel(
            controls,
            text="0/0",
            font=ctk.CTkFont(size=12),
            text_color=self.muted_color,
        )
        self.progress_label.grid(row=12, column=0, sticky="e", padx=18, pady=(0, 6))

        self.progress_bar = ctk.CTkProgressBar(
            controls,
            height=8,
            progress_color=self.accent_color,
            fg_color=self.panel_alt,
        )
        self.progress_bar.grid(row=13, column=0, sticky="ew", padx=18, pady=(0, 10))
        self.progress_bar.set(0)

        self.status_label = ctk.CTkLabel(
            controls,
            text="Pronto",
            font=ctk.CTkFont(size=12),
            text_color=self.muted_color,
            anchor="w",
            justify="left",
        )
        self.status_label.grid(row=14, column=0, sticky="ew", padx=18, pady=(0, 18))

    def _load_initial_script(self) -> None:
        roteiro_path = app_dir() / "roteiro.txt"
        if roteiro_path.exists():
            self.script_box.delete("1.0", "end")
            self.script_box.insert("1.0", roteiro_path.read_text(encoding="utf-8"))
        else:
            self.script_box.insert(
                "1.0",
                "Cole aqui o roteiro que sera transformado em narracao.",
            )
        self._update_character_count()

    def _on_close(self) -> None:
        stop_preview_audio()
        self.destroy()

    def _update_character_count(self, event: object | None = None) -> None:
        text = self.script_box.get("1.0", "end-1c")
        count = len(text)
        label = "1 caractere" if count == 1 else f"{count} caracteres"
        self.character_count_label.configure(text=label)

    def _sync_voice_title(self) -> None:
        self.current_voice_title.configure(text=self.voice_var.get())

    def _on_voice_change(self, selected_voice: str) -> None:
        self._sync_voice_title()

    def _on_rate_change(self, value: float) -> None:
        self.rate_value.configure(text=format_rate(round(value)))

    def _on_pitch_change(self, value: float) -> None:
        self.pitch_value.configure(text=format_pitch(round(value)))

    def _start_voice_refresh(self) -> None:
        """Atualiza a lista de vozes em segundo plano para nao travar a GUI."""
        if self.voice_thread and self.voice_thread.is_alive():
            return

        self.voice_thread = threading.Thread(target=self._voice_refresh_worker, daemon=True)
        self.voice_thread.start()

    def _voice_refresh_worker(self) -> None:
        try:
            catalog = asyncio.run(fetch_edge_voice_catalog())

            if catalog:
                save_voice_cache(catalog)
                self.ui_queue.put(("voices", catalog))
            else:
                self.ui_queue.put(("log", "Nao encontrei vozes pt-BR/en-US na consulta online."))

        except Exception as error:
            self.ui_queue.put(("log", f"Nao consegui atualizar vozes online: {error}"))

    def _apply_voice_catalog(self, catalog: list[dict]) -> None:
        """Atualiza o dropdown mantendo a voz selecionada quando possivel."""
        current_label = self.voice_var.get()
        current_short_name = self.voice_map.get(current_label)

        next_map = voice_map_from_catalog(catalog)
        if not next_map:
            return

        self.voice_catalog = sort_voice_catalog(catalog)
        self.voice_map = next_map

        next_values = list(self.voice_map.keys())
        self.voice_menu.configure(values=next_values)

        if current_short_name and current_short_name in self.voice_map.values():
            for label, short_name in self.voice_map.items():
                if short_name == current_short_name:
                    self.voice_var.set(label)
                    break
        else:
            self.voice_var.set(next_values[0])

        self._sync_voice_title()

    def _choose_output_dir(self) -> None:
        selected_dir = filedialog.askdirectory(initialdir=str(self.output_dir))
        if selected_dir:
            self.output_dir = Path(selected_dir)
            self.output_label.configure(text=str(self.output_dir))

    def _open_output_dir(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(self.output_dir)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open", str(self.output_dir)])

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.generate_button.configure(state=state)
        self.voice_menu.configure(state=state)
        self.output_button.configure(state=state)
        self.preview_button.configure(state=state)

        if busy:
            self.generate_button.configure(text="Gerando...")
        else:
            self.generate_button.configure(text="Gerar Dublagem")

    def _clear_log(self) -> None:
        self.status_label.configure(text="Preparando...")

    def _append_log(self, message: str) -> None:
        self.status_label.configure(text=message)

    def _set_preview_busy(self, busy: bool) -> None:
        if busy:
            self.preview_button.configure(state="disabled", text="Preparando prévia...")
        else:
            self.preview_button.configure(state="normal", text="Prévia do texto")

    def _start_preview(self) -> None:
        if self.preview_thread and self.preview_thread.is_alive():
            return

        preview_text = build_preview_text(self.script_box.get("1.0", "end-1c"))
        if not preview_text:
            messagebox.showwarning(APP_NAME, "Cole um texto antes de ouvir a prévia.")
            return

        voice_label = self.voice_var.get()
        voice = self.voice_map.get(voice_label)
        if not voice:
            messagebox.showerror(APP_NAME, "A voz selecionada nao esta disponivel.")
            return

        rate = format_rate(round(self.rate_slider.get()))
        pitch = format_pitch(round(self.pitch_slider.get()))

        self._set_preview_busy(True)
        self._append_log("Preparando prévia...")

        self.preview_thread = threading.Thread(
            target=self._preview_worker,
            args=(preview_text, voice, rate, pitch),
            daemon=True,
        )
        self.preview_thread.start()

    def _preview_worker(self, preview_text: str, voice: str, rate: str, pitch: str) -> None:
        try:
            wav_path = asyncio.run(
                generate_preview_audio(
                    text=preview_text,
                    voice=voice,
                    rate=rate,
                    pitch=pitch,
                )
            )
            play_preview_audio(wav_path)
            self.ui_queue.put(("preview_done", None))
        except Exception as error:
            self.ui_queue.put(("preview_error", str(error)))

    def _start_generation(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            return

        raw_text = self.script_box.get("1.0", "end").strip()
        if not raw_text:
            messagebox.showwarning(APP_NAME, "Cole um roteiro antes de gerar a dublagem.")
            return

        voice_label = self.voice_var.get()
        voice = self.voice_map.get(voice_label)
        if not voice:
            messagebox.showerror(APP_NAME, "A voz selecionada nao esta disponivel. Atualize a lista e tente novamente.")
            return

        rate = format_rate(round(self.rate_slider.get()))
        pitch = format_pitch(round(self.pitch_slider.get()))

        self._clear_log()
        self.progress_bar.set(0)
        self.progress_label.configure(text="0/0")
        self._set_busy(True)

        self.worker_thread = threading.Thread(
            target=self._generation_worker,
            args=(raw_text, voice, rate, pitch, self.output_dir),
            daemon=True,
        )
        self.worker_thread.start()

    def _generation_worker(
        self,
        raw_text: str,
        voice: str,
        rate: str,
        pitch: str,
        output_dir: Path,
    ) -> None:
        def log(message: str) -> None:
            self.ui_queue.put(("log", message))

        def progress(value: float, label: str) -> None:
            self.ui_queue.put(("progress", (value, label)))

        try:
            output_path = asyncio.run(
                generate_dubbing(
                    raw_text=raw_text,
                    voice=voice,
                    rate=rate,
                    pitch=pitch,
                    output_dir=output_dir,
                    log=log,
                    progress=progress,
                )
            )
            self.ui_queue.put(("done", output_path))

        except Exception as error:
            self.ui_queue.put(("error", str(error)))

    def _process_ui_queue(self) -> None:
        try:
            while True:
                event, payload = self.ui_queue.get_nowait()

                if event == "log":
                    self._append_log(str(payload))

                elif event == "progress":
                    value, label = payload  # type: ignore[misc]
                    self.progress_bar.set(float(value))
                    self.progress_label.configure(text=str(label))

                elif event == "voices":
                    catalog = payload  # type: ignore[assignment]
                    self._apply_voice_catalog(catalog)
                    self._append_log(f"Vozes atualizadas: {len(self.voice_map)} opcoes pt-BR/en-US.")

                elif event == "preview_done":
                    self._set_preview_busy(False)
                    self._append_log("Reproduzindo prévia.")

                elif event == "preview_error":
                    self._set_preview_busy(False)
                    self._append_log("Nao foi possivel tocar a prévia.")
                    messagebox.showerror(APP_NAME, f"Nao foi possivel tocar a prévia:\n\n{payload}")

                elif event == "done":
                    self._set_busy(False)
                    self.progress_bar.set(1)
                    self.progress_label.configure(text="Finalizado")
                    self._append_log("Dublagem concluida com sucesso.")
                    messagebox.showinfo(APP_NAME, f"Arquivo criado:\n{payload}")

                elif event == "error":
                    self._set_busy(False)
                    self._append_log(f"ERRO: {payload}")
                    messagebox.showerror(APP_NAME, f"A dublagem nao foi concluida:\n\n{payload}")

        except queue.Empty:
            pass

        self.after(120, self._process_ui_queue)


if __name__ == "__main__":
    app = DublagemApp()
    app.mainloop()
