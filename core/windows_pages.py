"""The settings pages of Windows by their usual names, so that nobody has to search for them.

Opening a page changes nothing. What is changed there goes through the usual checks. Pages about
security, accounts and recovery are left out on purpose.
"""

PAGES: dict[str, str] = {
    "sound": "sound", "volume per app": "apps-volume", "display": "display", "night light": "nightlight",
    "colours and dark mode": "personalization-colors", "background": "personalization-background",
    "lock screen": "lockscreen", "taskbar": "taskbar", "start menu": "personalization-start",
    "fonts": "fonts", "bluetooth": "bluetooth", "printers": "printers", "mouse": "mousetouchpad",
    "touchpad": "devices-touchpad", "keyboard and typing": "typing", "wifi": "network-wifi",
    "network": "network-status", "notifications": "notifications", "do not disturb": "quiethours",
    "power and sleep": "powersleep", "storage": "storagesense", "multitasking": "multitasking",
    "clipboard history": "clipboard", "installed apps": "appsfeatures", "default apps": "defaultapps",
    "startup apps": "startupapps", "date and time": "dateandtime", "language and region": "regionlanguage",
    "text size": "easeofaccess-display", "magnifier": "easeofaccess-magnifier",
    "about this pc and windows version": "about",
}

# What is on each page, for choosing the right one.
CONTENTS = """sound: speakers, headphones, microphone, output and input device, volume
volume per app: a different loudness for each program
display: brightness, resolution, size of everything, scale, several monitors, orientation
night light: warmer, less blue light in the evening
colours and dark mode: dark or light mode, accent colour, transparency
background: wallpaper
lock screen: picture and widgets before signing in
taskbar: its icons, alignment, hiding it, search box, widgets
start menu: its layout and recommendations
fonts: install or remove fonts
bluetooth: connect headphones, phones, controllers and other devices without a cable
printers: add printers and scanners, printing preferences, default printer
mouse: pointer speed, main button, scrolling, pointer size
touchpad: gestures, tapping, sensitivity
keyboard and typing: autocorrect, suggestions, spelling
wifi: wireless networks, connect to one
network: internet connection, VPN, flight mode, data usage
notifications: which programs may show messages
do not disturb: silence messages for some time
power and sleep: when screen and computer turn off, power mode, battery
storage: free space, what fills the disk, clean up
multitasking: snapping windows, virtual desktops, alt+tab
clipboard history: remember several copied things
installed apps: uninstall, change or move a program
default apps: which program opens links, PDF files, photos or music
startup apps: programs that start together with Windows
date and time: clock, time zone
language and region: add languages, keyboard layout, date format
text size: bigger letters everywhere
magnifier: enlarge part of the screen
about this pc and windows version: computer name, version, processor, memory"""
