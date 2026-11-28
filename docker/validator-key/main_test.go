package main

import (
	"bytes"
	"testing"

	"github.com/cometbft/cometbft/crypto/mldsa65"
	cmtjson "github.com/cometbft/cometbft/libs/json"
	"github.com/cometbft/cometbft/privval"
)

func TestFilePVSignsWithTheGeneratedKey(t *testing.T) {
	var out bytes.Buffer
	if err := expand(bytes.NewReader(make([]byte, 32)), &out); err != nil {
		t.Fatal(err)
	}
	var key privval.FilePVKey
	if err := cmtjson.Unmarshal(out.Bytes(), &key); err != nil {
		t.Fatal(err)
	}
	if key.PubKey.Type() != mldsa65.KeyType || !key.PrivKey.PubKey().Equals(key.PubKey) || !bytes.Equal(key.Address, key.PubKey.Address()) {
		t.Fatal("inconsistent ML-DSA-65 FilePV")
	}
	message := []byte("CometBFT interop")
	sig, err := key.PrivKey.Sign(message)
	if err != nil || !key.PubKey.VerifySignature(message, sig) || len(sig) != 3309 {
		t.Fatal("cannot sign and verify with native CometBFT")
	}
}

func TestRefuseWrongSeedLengths(t *testing.T) {
	for _, n := range []int{0, 31, 33, 10000} {
		if err := expand(bytes.NewReader(make([]byte, n)), new(bytes.Buffer)); err == nil {
			t.Errorf("accepted %d bytes", n)
		}
	}
}
