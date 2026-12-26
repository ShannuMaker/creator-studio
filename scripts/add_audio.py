import os
from gtts import gTTS
from moviepy import VideoFileClip, AudioFileClip, CompositeAudioClip
from moviepy.audio.fx import AudioLoop

def add_voiceover_and_music(
    video_path,
    script_text,
    music_path="assets/bg_music.mp3",
    final_output="output/kids_whiteboard.mp4",
    music_volume=0.15
):
    audio_path = "output/voiceover.mp3"
    tts = gTTS(text=script_text, lang="en", slow=False)
    tts.save(audio_path)

    video = VideoFileClip(video_path)
    voiceover = AudioFileClip(audio_path)

    if music_path and os.path.exists(music_path):
        bg_music = AudioFileClip(music_path)
        if bg_music.duration < video.duration:
            bg_music = bg_music.with_effects([AudioLoop(duration=video.duration)])
        else:
            bg_music = bg_music.subclipped(0, video.duration)
        bg_music = bg_music.with_volume_scaled(music_volume)
        final_audio = CompositeAudioClip([bg_music, voiceover])
    else:
        print(f"No background music found at {music_path}. Using voiceover only.")
        final_audio = voiceover

    final_video = video.with_audio(final_audio)
    final_video.write_videofile(final_output, codec="libx264", audio_codec="aac")

    video.close()
    voiceover.close()
    final_video.close()

if __name__ == "__main__":
    script = "Hello friends! Watch as we draw a bright, happy dinosaur together!"
    add_voiceover_and_music("output/silent_animation.mp4", script)
