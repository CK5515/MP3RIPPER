from pytube import YouTube
from moviepy.editor import *
import os, shutil


def get_mp3():
    url = input("Enter link-> ")
    print("Converting")
    mp4 = YouTube(url).streams.get_lowest_resolution().download()
    mp3 = mp4.split(".mp4", 1)[0] + f".mp3"

    video_clip = VideoFileClip(mp4)
    audio_clip = video_clip.audio
    audio_clip.write_audiofile(mp3)

    audio_clip.close()
    video_clip.close()

    os.remove(mp4)  # Remove video file after conversion
    shutil.move(mp3, r"D:\YTD")


i = 0
while i < 1:
    get_mp3()
