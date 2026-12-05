"""
Nix Voice System - Configuration Settings
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables
env_path = Path(__file__).parent / '.env'
load_dotenv(env_path)

class Settings:
    # Twilio
    TWILIO_ACCOUNT_SID: str = os.getenv('TWILIO_ACCOUNT_SID', '')
    TWILIO_AUTH_TOKEN: str = os.getenv('TWILIO_AUTH_TOKEN', '')
    TWILIO_PHONE_NUMBER: str = os.getenv('TWILIO_PHONE_NUMBER', '')
    
    # Deepgram
    DEEPGRAM_API_KEY: str = os.getenv('DEEPGRAM_API_KEY', '')
    
    # ElevenLabs
    ELEVENLABS_API_KEY: str = os.getenv('ELEVENLABS_API_KEY', '')
    ELEVENLABS_VOICE_ID: str = os.getenv('ELEVENLABS_VOICE_ID', '')
    
    # Server
    SERVER_HOST: str = os.getenv('SERVER_HOST', '0.0.0.0')
    SERVER_PORT: int = int(os.getenv('SERVER_PORT', '8080'))
    PUBLIC_URL: str = os.getenv('PUBLIC_URL', '')
    
    # agent gateway
    CLAWDBOT_GATEWAY_URL: str = os.getenv('CLAWDBOT_GATEWAY_URL', 'http://127.0.0.1:18789')
    CLAWDBOT_GATEWAY_TOKEN: str = os.getenv('CLAWDBOT_GATEWAY_TOKEN', '')
    
    # Audio Settings
    SAMPLE_RATE: int = 8000  # Twilio uses 8kHz mulaw
    CHANNELS: int = 1
    
    # STT Settings
    STT_LANGUAGE: str = 'es'  # Spanish
    STT_MODEL: str = 'nova-2'  # Deepgram's best model
    
    # TTS Settings
    TTS_MODEL: str = 'eleven_multilingual_v2'
    TTS_STABILITY: float = 0.5
    TTS_SIMILARITY_BOOST: float = 0.75

settings = Settings()
