import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from utils.logging_setup import configure_logging, log_failure
from utils.interaction_errors import handle_interaction_error

logger = logging.getLogger('music_bot.main')


class MusicBot(commands.Bot):

    async def setup_hook(self):
        await self.load_extension('cogs.music')

        synced = await self.tree.sync()

        logger.info('%d comandos sincronizados!', len(synced))

        for command in synced:
            logger.debug('Comando sincronizado: /%s', command.name)

    async def on_ready(self):
        logger.info('Bot online. O cativeiro está oficialmente aberto.')

        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.listening,
                name='Um som pros felas'
            )
        )


intents = discord.Intents.default()
intents.message_content = True

bot = MusicBot(
    command_prefix='!',
    intents=intents
)


@bot.tree.command(name='ping', description='Verifica a latência do bot.')
async def ping(interaction: discord.Interaction):
    latency = round(bot.latency * 1000)

    await interaction.response.send_message(
        f'Tô vivo, desgraça! Latência: {latency}ms.'
    )


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error):
    await handle_interaction_error(interaction, error, source='slash command')


def main():
    configure_logging()
    load_dotenv()
    token = os.getenv('DISCORD_TOKEN')

    if not token:
        logger.error('DISCORD_TOKEN não configurado.')
        raise RuntimeError('Token não encontrado no .env.')

    try:
        bot.run(token)
    except Exception as error:
        log_failure(logger, 'Falha na execução do bot', error)
        raise


if __name__ == '__main__':
    main()
