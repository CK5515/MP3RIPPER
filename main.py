from pytube import YouTube
from moviepy.editor import *
import os, shutil

def get_mp3():
    url = input("Enter link-> ")
    print("Converting")
    mp4 = YouTube(url).streams.get_lowest_resolution().download() # No point to get_highest_resolution() if you are not interested in video
    mp3 = mp4.split(".mp4", 1)[0] + f".mp3" # Format can be changed by replace .mp3 to .wav for example

    video_clip = VideoFileClip(mp4)
    audio_clip = video_clip.audio
    audio_clip.write_audiofile(mp3)

    audio_clip.close()
    video_clip.close()

    os.remove(mp4)  # Remove video file after conversion
    shutil.move(mp3, r"C:\Folder\To\Save\Mp3s")


i = 0 # lines 23 to 25 can be replaced with get_mp3() for one time run
while i < 1:
    get_mp3()
