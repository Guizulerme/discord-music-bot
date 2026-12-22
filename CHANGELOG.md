
# Changelog

Histórico de desenvolvimento do Discord Music Bot, originalmente desenvolvido como DJ Cativeiro.

## [Unreleased]
- Adoção do nome Discord Music Bot no projeto, nas descrições dos comandos e na CI.
- Padronização dos nomes do serviço, da imagem e do container Docker, com guia de atualização para instalações existentes.
- Adoção do namespace `music_bot` nos logs e do prefixo `music_bot_` nos arquivos temporários, com preservação do banco, do arquivo de log e dos botões persistentes.

## [1.0.1]
- A fila avança quando o áudio trava, e retomar uma faixa pausada reinicia o prazo de detecção.
- O bot aguarda a limpeza das tarefas de áudio no desligamento. O processo de download recebe um ambiente restrito.
- O painel permanente só é editado quando o conteúdo muda, espaça tentativas após falhas da API e é recriado quando apagado.
- O histórico e as estatísticas passam a contar faixas concluídas. Cada ciclo completo no modo de repetição conta como uma reprodução.

## [1.0.0] - 2026-12-12
- Consolidação da documentação.
- Remoção de código legado.
- Remoção de dependências experimentais.
- Validação de 95 testes automatizados.

## [0.12.0]
- Containerização com Docker e Docker Compose.
- Compatibilidade com Linux.
- Persistência de dados e logs.
- Reinicialização automática do container.

## [0.11.0]
- Canal dedicado a pedidos musicais.
- Comando /setup.
- Painel permanente de reprodução.
- Recuperação do painel após reinicialização.

## [0.10.1]
- Correção do processamento de YouTube Mixes.

## [0.10.0]
- Banco de dados SQLite.
- Histórico persistente.
- Configurações individuais por servidor.
- Estatísticas de reprodução.

## [0.9.0]
- Unificação dos pedidos musicais.
- Limites de fila e requisições.
- Tratamento de erros e rotação de logs.

## [0.8.0]
- Download antecipado de músicas.
- Gerenciamento automático de cache.

## [0.7.0]
- Suporte a playlists.
- Versionamento com Git.

## [0.6.0]
- Refatoração da arquitetura.
- Separação de comandos, serviços e interface.
- Testes automatizados.

## Versões 0.1 a 0.5
- Desenvolvimento inicial do bot.
- Reprodução de áudio e gerenciamento de filas.
- Controles de reprodução.
- Painel interativo.
- Histórico e controle de volume.
