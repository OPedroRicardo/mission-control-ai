"""Interface CLI estilo Claude Code — usa Rich + prompt-toolkit."""
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from prompt_toolkit import PromptSession
from prompt_toolkit.styles import Style
import pyfiglet
from datetime import datetime

console = Console()
session = PromptSession(style=Style.from_dict({"prompt": "#06B6D4 bold"}))

def show_banner():
	"""Exibe banner ASCII colorido no início."""
	banner = pyfiglet.figlet_format("Mission Control", font="ansi_shadow")
	console.print(Text(banner, style="bold #06B6D4"))
	console.print(Panel.fit(
		"Sistema de monitoramento e análise por IA generativa.\n"
		"Use /help para ver os comandos · /exit para sair.\n"
		"Modelo: gpt-oss:120b via Ollama Cloud",
		title="◆ MISSION CONTROL", border_style="#06B6D4"
	))

def show_response(text):
	"""Renderiza resposta da IA em painel com timestamp."""
	now = datetime.now().strftime("%H:%M")
	console.print(Panel(text, title="◆ Mission Control",
											subtitle=now, border_style="#06B6D4"))

def show_data_banner():
    """Exibe banner AgroSat com pyfiglet."""
    banner = pyfiglet.figlet_format("AgroSat", font="ansi_shadow")
    console.print(Text(banner, style="bold #06B6D4"))
    console.print(Panel.fit(
        "Gerador de Dados — Telemetria · NDVI · Agro",
        title="◆ AGROSAT v1.0", border_style="#06B6D4"
    ))

def show_pipeline_step(step: str, title: str):
    """Exibe cabeçalho de etapa do pipeline."""
    console.print(f"\n[bold #06B6D4]{step}[/] [bold white]{title}[/]")

def show_success(msg: str):
    """Exibe mensagem de sucesso."""
    console.print(f"    [bold green]✓[/] {msg}")

def show_info(msg: str):
    """Exibe mensagem informativa."""
    console.print(f"    [bold #06B6D4]ℹ[/]  {msg}")

def show_task(msg: str):
    """Exibe mensagem de tarefa em andamento."""
    console.print(f"    [dim white]{msg}[/]")

def show_summary(elapsed: float, records: dict):
    """Exibe tabela final com resumo dos arquivos gerados."""
    table = Table(border_style="#06B6D4", show_header=True, header_style="bold #06B6D4")
    table.add_column("Arquivo", style="white")
    table.add_column("Registros", justify="right", style="bold green")
    for nome, qtd in records.items():
        table.add_row(nome, str(qtd))

    console.print(Panel(
        table,
        title=f"◆ Concluído em {elapsed:.1f}s",
        border_style="#06B6D4"
    ))

def run_cli(engine):
    """Loop principal da CLI."""
    show_banner()
    if not engine.is_ready():
        console.print(" ⚠ Engine status: AGUARDANDO IMPLEMENTAÇÃO ✗\n",
                                    style="yellow")

    while True:
        try:
            user_input = session.prompt("❯ ").strip()
        except (KeyboardInterrupt, EOFError):
            break

        if not user_input:
            continue
        if user_input == "/exit":
            break
        if user_input == "/help":
            console.print("Comandos: /help /status /about /clear /exit")
            continue
        if user_input == "/status":
            show_response(engine.status_snapshot())
            continue
        if user_input == "/clear":
            console.clear(); show_banner(); continue

        # Qualquer outra entrada vai para o motor de análise
        resposta = engine.analyze(user_input)
        show_response(resposta)
