# TextLabs

TextLabs e um aplicativo desktop para transformar roteiros em narracoes TTS usando `edge-tts`, `customtkinter` e FFmpeg.

## Recursos

- Interface desktop em Python com CustomTkinter.
- Vozes gratuitas do Microsoft Edge TTS.
- Vozes `PT-BR` e `EN-US` carregadas dinamicamente.
- Previa do texto usando o comeco do roteiro colado.
- Controle de velocidade e afinacao.
- Geracao em blocos com limite de concorrencia.
- Build portatil para Windows via PyInstaller.

## Requisitos para desenvolvimento

- Windows 64-bit.
- Python 3.12+.
- FFmpeg em `ffmpeg.exe` na raiz do projeto para compilar o executavel.
- Internet para gerar as vozes.

## Instalar dependencias

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Rodar em modo desenvolvimento

```powershell
.\.venv\Scripts\python.exe app.py
```

## Compilar o executavel

Coloque `ffmpeg.exe` na raiz do projeto e rode:

```powershell
.\build_exe.ps1
```

O executavel fica em:

```text
dist\TextLabs\TextLabs.exe
```

## Usar o release

Baixe o ZIP do release, extraia a pasta inteira e execute `TextLabs.exe`.

Nao execute o `.exe` diretamente de dentro do ZIP/RAR. Extraia antes.
