//go:build !windows

package main

import "log"

func main() { log.Fatal("OpenLive desktop pet requires Windows") }
