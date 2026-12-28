# DWR-Band-Selector
a simple gui for manually selecting cellular frequency bands when using **"D-Link DWR-930m"**, written in python 

it works through communicating with modem using AT commands through sprd-vcom-driver, which you need to manually compile in order to use this script https://github.com/mohyfahim/sprd-vcom-driver and point the script to the "sprd-at-tty" binary file

feel free to fork this script but be cautious of experimenting and sending the wrong AT commands since they can brick your device (been there done that), however all the AT commands in this script are verified to be safe and they were thoroughly tested on ****"D-Link DWR-930m"****, please note that using this on untested devices can also similarly **brick** or **crash** your device

bear in mind that this was most vibe-coded by claude
