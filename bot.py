
import os
import telebot

TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(TOKEN)

@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(message, "नमस्ते! आपका Royal Earning AI Assistant चालू है। 🤖")

@bot.message_handler(commands=["help"])
def help_command(message):
    bot.reply_to(message, "मदद के लिए /start लिखें।")

@bot.message_handler(func=lambda message: True)
def reply(message):
    bot.reply_to(message, "आपका संदेश मिल गया! AI Assistant तैयार हो रहा है।")

bot.infinity_polling()
