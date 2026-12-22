# Discord Music Bot

Bot de música de código aberto para Discord, desenvolvido em Python, com filas, playlists, painel interativo e persistência de dados. Cada pessoa pode hospedar a própria instância. O projeto começou como um exercício de desenvolvimento backend, arquitetura modular, testes automatizados e containerização. O DJ Cativeiro continua como instalação personalizada do servidor Boca de LAN.

> O projeto pode ser executado localmente com Docker. A integração com Spotify ainda não está disponível.

## Funcionalidades

- Reprodução de áudio a partir de links compatíveis, incluindo faixas, playlists e YouTube Mixes.
- Fila de até 80 faixas em espera, com remoção, reordenação e paginação.
- Controles de pausa, retomada, avanço, faixa anterior, volume, repetição e reprodução aleatória.
- Preparação antecipada das próximas três faixas para reduzir a espera entre reproduções.
- Canal musical dedicado, com pedidos por mensagem e painel interativo persistente.
- Histórico de reprodução, estatísticas e configurações por servidor armazenados em SQLite.
- Desconexão automática por inatividade ou canal de voz vazio.
- Limitação de pedidos, validação de links, tratamento de erros e logs com rotação.
- Execução em container Linux com Docker Compose.

Use apenas conteúdo para o qual você tenha autorização de acesso, download e reprodução, respeitando os termos das plataformas de origem.

## Tecnologias

| Tecnologia | Finalidade |
| --- | --- |
| Python 3.12 | Linguagem principal |
| discord.py | Integração com a API do Discord |
| asyncio | Execução assíncrona |
| yt-dlp | Extração de metadados e preparação de áudio |
| FFmpeg | Processamento e reprodução de áudio |
| Deno | Runtime JavaScript utilizado pelo yt-dlp |
| SQLite | Persistência de histórico e configurações |
| unittest | Testes automatizados |
| Docker e Docker Compose | Ambiente de execução isolado |
| Git | Controle de versão |

## Arquitetura

```text
discord-music-bot/
├── cogs/                    # Comandos, eventos e controle de voz
├── services/                # Regras da aplicação e serviços
│   ├── audio.py
│   ├── database.py
│   ├── downloader.py
│   ├── models.py
│   ├── player.py
│   ├── playlists.py
│   ├── prefetch.py
│   ├── rate_limiter.py
│   └── sources.py
├── views/                   # Embeds, botões e gerenciamento do painel
├── utils/                   # Formatação, logs e tratamento de erros
├── tests/                   # Testes automatizados
├── config.py                # Configurações não secretas
├── main.py                  # Ponto de entrada
├── requirements.txt         # Dependências Python
├── Dockerfile               # Construção da imagem
├── compose.yaml             # Configuração do container
├── .dockerignore
├── .gitignore
├── .env.example             # Modelo de variáveis de ambiente
└── README.md
```

O fluxo principal separa a recepção de pedidos no Discord, a validação e extração de metadados, o gerenciamento da fila e a preparação temporária do áudio. Os componentes de interface são mantidos separados da lógica do player. O SQLite armazena configurações e histórico; a fila em execução permanece em memória.

## Instalação

Para uma instalação nova, clone o [repositório no GitHub](https://github.com/Guizulerme/discord-music-bot):

```bash
git clone https://github.com/Guizulerme/discord-music-bot.git
cd discord-music-bot
```

### 1. Configurar o bot no Discord

1. Acesse o [Discord Developer Portal](https://discord.com/developers/applications) e crie uma aplicação com um bot.
2. Na seção **Bot**, habilite **Message Content Intent** para aceitar links enviados no canal musical.
3. Instale o bot no servidor utilizando os escopos `bot` e `applications.commands`.
4. Conceda as permissões necessárias nos canais utilizados: visualizar canais, enviar mensagens, inserir links (embeds), ler histórico, conectar e falar em canais de voz. Não é necessário conceder permissão de administrador ao bot.
5. Obtenha o token do bot e mantenha-o em segredo.

### 2. Configurar o ambiente

Na raiz do projeto, para uma instalação nova, crie um `.env` a partir do `.env.example`.

No PowerShell:

```powershell
Copy-Item .env.example .env
```

No Linux:

```bash
cp .env.example .env
```

Preencha o token na variável indicada no arquivo de exemplo. Se já existir um `.env` configurado, preserve-o.

Nunca publique o token, o `.env`, o banco de dados pessoal ou os logs privados no GitHub.

### 3. Executar com Docker (recomendado)

Pré-requisitos: Docker Engine em execução e Docker Compose. No Windows, pode-se utilizar Docker Desktop com WSL 2.

Na raiz do projeto:

```bash
docker compose config --quiet
docker compose up -d --build discord-music-bot
```

Consulte o estado e os logs:

```bash
docker compose ps discord-music-bot
docker compose logs -f discord-music-bot
```

Para interromper o bot:

```bash
docker compose stop discord-music-bot
```

Para iniciar novamente:

```bash
docker compose start discord-music-bot
```

Após alterações no código, reconstrua a imagem:

```bash
docker compose up -d --build discord-music-bot
```

Também é possível iniciar e parar o container pela interface do Docker Desktop. O computador hospedeiro e o Docker Engine precisam permanecer ligados. Docker não é um serviço de hospedagem remota.

### Alternativa: execução diretamente no Windows

Instale Python 3.12, FFmpeg e Deno e disponibilize os executáveis no PATH. No PowerShell, na raiz do projeto:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

Não execute simultaneamente a versão local em Python e o container utilizando o mesmo token.

## Utilização

Entre em um canal de voz do servidor e utilize os comandos do bot. Um usuário autorizado pode configurar o canal musical com `/setup canal:#nome-do-canal`. Após a configuração, links enviados nesse canal são processados como pedidos de música.

| Comando | Função |
| --- | --- |
| `/ping` | Verificar a resposta do bot |
| `/setup` | Configurar o canal musical |
| `/join` | Conectar ao canal de voz |
| `/play` | Adicionar uma faixa ou playlist por link |
| `/nowplaying` | Consultar a faixa atual |
| `/queue` | Consultar a fila |
| `/remove` | Remover uma faixa da fila |
| `/move` | Reordenar uma faixa |
| `/clearqueue` | Limpar a fila |
| `/volume` | Ajustar o volume |
| `/previous` | Retornar à faixa anterior |
| `/history` | Consultar o histórico |
| `/stats` | Consultar estatísticas de reprodução |
| `/settings` | Consultar ou alterar configurações do servidor, conforme permissões |

O painel interativo disponibiliza os principais controles de reprodução. Consulte a lista de comandos no próprio Discord para verificar parâmetros e demais comandos disponíveis.

## Persistência e manutenção

O Docker Compose monta os diretórios locais `data/` e `logs/` no container. Isso permite conservar o banco de dados SQLite e os registros ao reconstruir a imagem ou recriar o container.

Esses diretórios não devem ser versionados. Faça backups do banco de dados com o bot parado antes de migrações ou mudanças de ambiente. No Linux, garanta que o usuário do container tenha permissão de escrita nos diretórios montados.

A persistência do histórico e das configurações não significa que a fila de reprodução seja recuperada após desligar o bot.

### Atualizar uma instalação do DJ Cativeiro

1. Atualize os arquivos do projeto no diretório da instalação existente. Preserve o `.env` e os diretórios `data/` e `logs/`. Se precisar mudar de diretório, copie esses arquivos com a instância antiga parada antes de iniciar a nova.
2. Pare a instância antiga. Para o container padrão, use `docker stop --timeout 30 dj-cativeiro`. Se você personalizou o nome, use o nome que aparece em `docker ps -a`. Se o bot roda diretamente no Python, encerre o processo antigo. Confirme que nenhuma instância ainda usa o mesmo token antes de continuar.
3. Com o bot parado, faça backup de `data/` e `logs/`. Em Linux, mantenha as permissões de escrita para o UID `10001`.
4. Valide a configuração com `docker compose config --quiet` e inicie somente o serviço novo com `docker compose up -d --build discord-music-bot`. Confira `docker compose ps discord-music-bot`, os logs e um painel já publicado no Discord. O container antigo pode ficar parado durante a conferência. Para voltar a usá-lo, pare primeiro o serviço novo.

### Compatibilidade com instalações existentes

- `data/dj_cativeiro.db` mantém o caminho e o esquema existentes. O histórico, as estatísticas, as configurações e os dados dos painéis continuam no mesmo banco.
- `logs/dj_cativeiro.log` mantém a continuidade do arquivo e da rotação. As novas entradas do aplicativo usam o namespace `music_bot`.
- Os nove identificadores `dj_cativeiro:*` são usados pelos botões dos painéis já publicados. Eles permanecem válidos, assim como os nomes dos comandos slash.

## Testes

Para testar com Docker, construa uma imagem separada e execute a suíte em um container descartável, sem montar os dados da instalação nem fornecer o token:

```bash
docker build -t discord-music-bot:ci .
docker run --rm discord-music-bot:ci python -m unittest discover -s tests -v
```

Ou, com as dependências instaladas no ambiente virtual:

```bash
python -m unittest discover -s tests -v
```

Os testes automatizados verificam componentes da aplicação. A reprodução real, a conexão de voz e o funcionamento do painel devem também ser validados manualmente no Discord.

## Segurança

- Credenciais fornecidas por variáveis de ambiente.
- Container executado com usuário sem privilégios administrativos.
- Validação de links e limitação de solicitações.
- Arquivos privados excluídos do contexto de construção e do repositório.
- Dependências com versões fixadas em `requirements.txt`.

## Roadmap

A prioridade é a estabilidade e a documentação da versão inicial. A hospedagem remota e possíveis integrações futuras, como Spotify, serão avaliadas separadamente.

## Licença

Este projeto está licenciado sob a licença MIT.
Consulte o arquivo [LICENSE](LICENSE) para mais informações.
