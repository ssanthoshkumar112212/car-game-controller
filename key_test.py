import time
import pyautogui

print("Click the game within 8 seconds...")
time.sleep(8)

pyautogui.keyDown("j")
time.sleep(2)
pyautogui.keyUp("j")