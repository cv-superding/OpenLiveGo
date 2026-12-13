package speech

import "errors"

var errMP3 = errors.New("ElevenLabs returned invalid MP3")

// mp3Duration walks complete MPEG-1 Layer III frames at the requested 44.1 kHz.
// Count samples rather than trusting the response timestamps, nominal bitrate,
// or a VBR tag. This validates framing, not the compressed audio payload.
func mp3Duration(data []byte) (float64, error) {
	if len(data) >= 10 && string(data[:3]) == "ID3" {
		// ID3v2 stores the size excluding header and optional footer, in 7-bit bytes.
		if data[3] < 2 || data[3] > 4 {
			return 0, errMP3
		}
		size := 0
		for _, b := range data[6:10] {
			if b >= 128 {
				return 0, errMP3
			}
			size = size<<7 | int(b)
		}
		size += 10
		if data[3] == 4 && data[5]&0x10 != 0 {
			size += 10
		}
		if size > len(data) {
			return 0, errMP3
		}
		data = data[size:]
	}

	const rate = 44100
	kbps := [...]int{0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0}
	frames := 0
	for len(data) != 0 {
		if len(data) == 128 && string(data[:3]) == "TAG" { // ID3v1
			break
		}
		// Sync, MPEG version, layer, sample rate and reserved emphasis.
		if len(data) < 4 || data[0] != 0xff || data[1]&0xfe != 0xfa || data[2]&0x0c != 0 || data[3]&3 == 2 {
			return 0, errMP3
		}
		bitrate := kbps[data[2]>>4]
		padding := int(data[2] >> 1 & 1)
		size := 144000*bitrate/rate + padding
		if bitrate == 0 || size > len(data) {
			return 0, errMP3
		}
		data = data[size:]
		frames++
	}
	if frames < 2 {
		return 0, errMP3
	}
	return float64(frames*1152) / rate, nil
}
