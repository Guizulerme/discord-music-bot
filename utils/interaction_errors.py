"""Resposta segura a falhas inesperadas nos comandos e botões."""

import logging

import discord

from utils.logging_setup import log_failure

logger = logging.getLogger('music_bot.interactions')


async def handle_interaction_error(interaction, error, *, source):
    log_failure(logger, f'Falha inesperada em {source}', error)
    message = 'O rato tropeçou! Confira os logs e tente novamente.'

    try:
        if interaction.response.is_done():
            await interaction.followup.send(
                message, ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none()
            )
        else:
            await interaction.response.send_message(
                message, ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none()
            )
    except discord.DiscordException as response_error:
        log_failure(logger, 'Não foi possível responder à interação',
                    response_error)
