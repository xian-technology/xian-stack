// xian-validator-key converts a raw 32-byte seed on stdin to CometBFT's
// ML-DSA-65 FilePV key JSON on stdout. Both streams contain private material.
package main

import (
	"bytes"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"

	"github.com/cometbft/cometbft/crypto/mldsa65"
	cmtjson "github.com/cometbft/cometbft/libs/json"
	"github.com/cometbft/cometbft/privval"
)

func expand(in io.Reader, out io.Writer) error {
	seed, err := io.ReadAll(io.LimitReader(in, mldsa65.SeedSize+1))
	if err != nil {
		return err
	}
	if len(seed) != mldsa65.SeedSize {
		return errors.New("expected a raw 32-byte ML-DSA-65 seed on stdin")
	}
	private, err := mldsa65.GenPrivKeyFromSeed(seed)
	if err != nil {
		return err
	}
	public := private.PubKey()
	encoded, err := cmtjson.Marshal(privval.FilePVKey{Address: public.Address(), PubKey: public, PrivKey: private})
	if err != nil {
		return err
	}
	_, err = out.Write(encoded)
	return err
}

// FilePV loading derives the address and public key from the private key.
// Check that all three operator-supplied fields describe the same signer.
func readKey(in io.Reader) (privval.FilePVKey, error) {
	var key privval.FilePVKey
	const maxKeyFile = 32 * 1024
	data, err := io.ReadAll(io.LimitReader(in, maxKeyFile+1))
	if err != nil {
		return key, err
	}
	if len(data) > maxKeyFile {
		return key, errors.New("validator key JSON too large")
	}
	if err = cmtjson.Unmarshal(data, &key); err != nil {
		return key, errors.New("invalid CometBFT FilePV key JSON")
	}
	if key.PrivKey == nil || key.PubKey == nil || key.PrivKey.Type() != mldsa65.KeyType || !key.PrivKey.PubKey().Equals(key.PubKey) || !bytes.Equal(key.PubKey.Address(), key.Address) {
		return key, errors.New("inconsistent ML-DSA-65 FilePV key")
	}
	return key, nil
}

// prove accepts only the validator contract's enrollment transcript. Never
// expose a general message-signing command for a CometBFT consensus key.
func prove(in io.Reader, out io.Writer, chain, member string) error {
	rawMember, err := hex.DecodeString(member)
	if err != nil || len(rawMember) != 32 || hex.EncodeToString(rawMember) != member || len(chain) == 0 || len(chain) > 50 {
		return errors.New("expected a CometBFT chain ID and a canonical Xian member address")
	}
	key, err := readKey(in)
	if err != nil {
		return err
	}
	transcript := strings.Join([]string{"xian-validator-key-v1", chain, member, hex.EncodeToString(key.PubKey.Bytes())}, "\n")
	sig, err := key.PrivKey.Sign([]byte(transcript))
	if err != nil {
		return err
	}
	_, err = out.Write(sig)
	return err
}

func main() {
	var err error
	switch {
	case len(os.Args) == 1:
		err = expand(os.Stdin, os.Stdout)
	case len(os.Args) == 2 && os.Args[1] == "check":
		_, err = readKey(os.Stdin)
	case len(os.Args) == 4 && os.Args[1] == "prove":
		err = prove(os.Stdin, os.Stdout, os.Args[2], os.Args[3])
	default:
		err = errors.New("usage: xian-validator-key [check | prove CHAIN_ID MEMBER]")
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
