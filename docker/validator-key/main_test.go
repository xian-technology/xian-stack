package main

import (
	"bytes"
	"encoding/hex"
	"strings"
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

func TestProofBindsChainMemberAndConsensusKey(t *testing.T) {
	var file, proof bytes.Buffer
	if err := expand(bytes.NewReader(make([]byte, 32)), &file); err != nil {
		t.Fatal(err)
	}
	var key privval.FilePVKey
	if err := cmtjson.Unmarshal(file.Bytes(), &key); err != nil {
		t.Fatal(err)
	}
	account := strings.Repeat("01", 32)
	if err := prove(&file, &proof, "chain-A", account); err != nil {
		t.Fatal(err)
	}
	message := "xian-validator-key-v1\nchain-A\n" + account + "\n" + hex.EncodeToString(key.PubKey.Bytes())
	if !key.PubKey.VerifySignature([]byte(message), proof.Bytes()) {
		t.Fatal("invalid proof")
	}
	if key.PubKey.VerifySignature([]byte(strings.Replace(message, "chain-A", "chain-B", 1)), proof.Bytes()) {
		t.Fatal("proof accepted on different chain")
	}
}

func TestRefuseFalseFilePVAddress(t *testing.T) {
	var file bytes.Buffer
	if err := expand(bytes.NewReader(make([]byte, 32)), &file); err != nil {
		t.Fatal(err)
	}
	var key privval.FilePVKey
	if err := cmtjson.Unmarshal(file.Bytes(), &key); err != nil {
		t.Fatal(err)
	}
	data := bytes.Replace(file.Bytes(), []byte(key.Address.String()), []byte(strings.Repeat("AB", 20)), 1)
	if _, err := readKey(bytes.NewReader(data)); err == nil {
		t.Fatal("accepted inconsistent FilePV")
	}
}
