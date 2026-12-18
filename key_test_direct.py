import time
import pydirectinput

print("Click the game within 8 seconds...")
time.sleep(8)

pydirectinput.keyDown("j")
time.sleep(2)
pydirectinput.keyUp("j")